import re
from urllib.parse import quote

from app.models.research import Conclusion

References = dict[str, tuple[int, dict[str, None]]]


def missing_cells(state: dict, findings: list[dict]) -> list[str]:
    plan = state.get("plan")
    if not plan:
        return ["尚未制定研究计划"]
    covered = {(item["subject"], item["dimension"]) for item in findings}
    return [
        f"{subject} / {dimension}"
        for subject in plan["subjects"]
        for dimension in plan["dimensions"]
        if (subject, dimension) not in covered
    ]


def select_findings(state: dict, ids: list[str] | None) -> tuple[list[dict], list[str]]:
    saved = state["findings"]
    plan = state.get("plan")
    selected_ids = list(dict.fromkeys(ids)) if ids is not None else list(saved)
    invalid = [key for key in selected_ids if key not in saved]
    selected = []
    for key in selected_ids:
        found = saved.get(key)
        if (
            found is None
            or not plan
            or found["subject"] not in plan["subjects"]
            or found["dimension"] not in plan["dimensions"]
        ):
            continue
        if not found["citations"] or any(locate(state, ref) is None for ref in found["citations"]):
            invalid.append(key)
            continue
        selected.append(found)
    return selected, invalid


def locate(state: dict, ref: dict) -> tuple[dict, dict] | None:
    source = state["sources"].get(ref["source_id"])
    if source:
        for excerpt in source["excerpts"]:
            if excerpt["id"] == ref["excerpt_id"]:
                return source, excerpt
    return None


def md(value: str) -> str:
    value = " ".join(value.split()).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    return re.sub(r"([\\`*_{}\[\]()#+!|])", r"\\\1", value)


def source_reference(source: dict) -> str:
    title = md(source["title"])
    if attachment_kind := source.get("attachment_kind"):
        kind = "图片识读" if attachment_kind == "image" else "文档正文"
        return f"{title}（用户附件，{kind}）"
    url = quote(source["url"], safe=":/?#@!$&'*+,;=%[]")
    return f"[{title}]({url})"


def validate_conclusions(
    state: dict, findings: list[dict], conclusions: list[Conclusion]
) -> tuple[list[Conclusion], list[str]]:
    dimensions = (state.get("plan") or {}).get("dimensions", [])
    selected, _ = select_findings(state, [item["id"] for item in findings])
    by_id = {item["id"]: item for item in selected}
    subjects = {
        dimension: {item["subject"] for item in selected if item["dimension"] == dimension}
        for dimension in dimensions
    }
    valid = []
    issues = []
    for item in conclusions:
        if not subjects.get(item.dimension):
            issues.append(f"{item.dimension} 缺少可支持结论的发现。")
            continue
        if not item.finding_ids or any(
            key not in by_id or by_id[key]["dimension"] != item.dimension
            for key in item.finding_ids
        ):
            issues.append(f"{item.dimension} 的结论必须引用本维度已选发现。")
            continue
        referenced_subjects = {by_id[key]["subject"] for key in item.finding_ids}
        if len(subjects[item.dimension]) >= 2 and len(referenced_subjects) < 2:
            issues.append(f"{item.dimension} 的比较结论须引用至少两个比较对象的发现。")
            continue
        valid.append(item)
    covered = {item.dimension for item in valid}
    issues.extend(
        f"{dimension} 尚无有效结论。"
        for dimension in dimensions
        if subjects[dimension] and dimension not in covered
    )
    return valid, list(dict.fromkeys(issues))


def _reference_indices(findings: list[dict], refs: References) -> str:
    cited = {}
    for finding in findings:
        for ref in finding["citations"]:
            index, excerpts = refs.setdefault(ref["source_id"], (len(refs) + 1, {}))
            excerpts.setdefault(ref["excerpt_id"], None)
            cited.setdefault(index, None)
    return " ".join(f"[{index}]" for index in cited)


def _conclusion_lines(
    state: dict,
    findings: list[dict],
    conclusions: list[Conclusion],
    refs: References,
) -> list[str]:
    if not findings:
        return ["目前无法形成可验证的结论。已获取的资料尚未转化为带引用的研究发现。"]

    valid, _ = validate_conclusions(state, findings, conclusions)
    by_id = {item["id"]: item for item in findings}
    plan = state["plan"]
    lines = []
    for dimension in plan["dimensions"]:
        synthesized = [item for item in valid if item.dimension == dimension]
        if synthesized:
            for item in synthesized:
                indices = _reference_indices([by_id[key] for key in item.finding_ids], refs)
                lines.append(f"- **{md(dimension)}** {md(item.claim)} {indices}")
            continue
        first_by_subject = {}
        for item in findings:
            if item["dimension"] == dimension:
                first_by_subject.setdefault(item["subject"], item)
        if not first_by_subject:
            continue
        supported = [
            f"**{md(item['subject'])}** {md(item['claim'])} {_reference_indices([item], refs)}"
            for item in first_by_subject.values()
        ]
        detail = " ".join(supported)
        if len(first_by_subject) < 2 and len(plan["subjects"]) >= 2:
            detail = f"目前仅有一个对象的可引用证据，横向差异仍待核验。{detail}"
        lines.append(f"- **{md(dimension)}** {detail}")
    gaps = missing_cells(state, findings)
    if gaps:
        lines.append(f"- **证据范围** 还有 {len(gaps)} 个对象与维度的组合待核验，见下方待验证项。")
    return lines


def _comparison_rows(plan: dict, findings: list[dict], refs: References) -> list[str]:
    cells: dict[tuple[str, str], list[dict]] = {}
    for item in findings:
        cells.setdefault((item["subject"], item["dimension"]), []).append(item)

    headers = ["比较对象", *map(md, plan["dimensions"])]
    rows = [
        "| " + " | ".join(headers) + " |",
        "| " + " | ".join("---" for _ in headers) + " |",
    ]
    for subject in plan["subjects"]:
        columns = [f"**{md(subject)}**"]
        for dimension in plan["dimensions"]:
            items = cells.get((subject, dimension), [])
            observations = [
                f"{md(item['claim'])} {_reference_indices([item], refs)}" for item in items
            ]
            columns.append(" ".join(observations) if observations else "待验证")
        rows.append("| " + " | ".join(columns) + " |")
    return rows


def render_report(
    run: dict,
    state: dict,
    findings: list[dict],
    questions: list[str],
    *,
    reason: str | None = None,
    conclusions: list[Conclusion] | None = None,
) -> str:
    lines = ["# 研究报告", "", f"**任务** {md(run['task'])}", ""]
    if reason:
        lines.extend([f"> 部分结果。{md(reason)}", ""])
    findings, _ = select_findings(state, [item["id"] for item in findings])
    refs: References = {}
    lines.extend(["## 结论", "", *_conclusion_lines(state, findings, conclusions or [], refs), ""])
    plan = state.get("plan")
    if plan:
        lines.extend(
            [
                "## 研究范围",
                "",
                "- 对象：" + "、".join(map(md, plan["subjects"])),
                "- 维度：" + "、".join(map(md, plan["dimensions"])),
                "",
            ]
        )
    lines.extend(["## 比较与发现", ""])
    if plan and findings:
        lines.extend([*_comparison_rows(plan, findings, refs), ""])
    else:
        lines.extend(["尚无可验证的研究发现。", ""])
    gaps = missing_cells(state, findings)
    if gaps or questions:
        lines.extend(
            ["## 待验证项", "", *[f"- {md(item)}" for item in dict.fromkeys(gaps + questions)], ""]
        )
    if refs:
        lines.extend(["## 来源与摘录", ""])
        for source_id, (index, excerpt_ids) in refs.items():
            source = state["sources"][source_id]
            title = source_reference(source)
            fetched_at = source["fetched_at"][:10]
            fragments = "、".join(map(md, excerpt_ids))
            lines.extend(
                [
                    f"{index}. {title}（读取于 {fetched_at}）",
                    f"   来源 ID {md(source_id)}，片段 {fragments}。",
                    "",
                ]
            )
    return "\n".join(lines).strip() + "\n"
