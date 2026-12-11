import asyncio
import logging
import random
import time
from contextlib import suppress
from urllib.parse import urlsplit, urlunsplit

from app.employees.deep_researcher.employee import (
    checkpoint,
    employee_spec,
    tool_registry,
    update_plan,
)
from app.employees.deep_researcher.synthesis import SynthesisError, synthesize_report
from app.employees.deep_researcher.verifier import (
    missing_cells,
    render_report,
    select_findings,
    validate_conclusions,
)
from app.harness.action_parser import InvalidAction, parse_action
from app.harness.context_manager import (
    allowed_actions,
    available_tools,
    discovered_candidates,
    messages,
)
from app.infra.gateway.model_gateway import ModelCallError, ModelGateway
from app.infra.state.sqlite import BudgetExceeded, Lease, LeaseLost, Store
from app.infra.tools.registry import ToolError
from app.models.research import ACTION, Finish, RevisePlan, ToolCall, source_read_settings

LOGGER = logging.getLogger(__name__)
MAX_ATTEMPTS = 3
MAX_STALLED = 8
_FORCED_SYNTHESIS_REASONS = {
    "stalled": "连续多步未获得新证据，已基于已读资料生成阶段性报告。",
    "budget_limit": "临近任务预算上限，已基于已读资料生成阶段性报告。",
    "repair_fallback": "动作校验未通过，已基于已读资料生成阶段性报告。",
}


def _normalize_url_key(url: str) -> str:
    try:
        parts = urlsplit(url.strip())
        scheme = parts.scheme.lower()
        host = (parts.hostname or "").lower().rstrip(".")
        if not scheme or not host:
            return url.strip()
        port = parts.port
        netloc = host if (port is None or (scheme == "https" and port == 443)) else f"{host}:{port}"
        path = parts.path.rstrip("/") or "/"
        return urlunsplit((scheme, netloc, path, parts.query, ""))
    except ValueError:
        return url.strip()


def record(state: dict, value: dict, *, progress: bool = False) -> None:
    state["observations"] = [*state["observations"][-11:], {**value, "progress": progress}]
    state["stalled"] = 0 if progress else state["stalled"] + 1


def event(stage: str, event_type: str, message: str, **detail) -> dict:
    return {"stage": stage, "type": event_type, "message": message, **detail}


def ground_plan(state: dict, decision: RevisePlan) -> RevisePlan:
    previous = state["plan"] or {}
    old_subjects = set(previous.get("subjects", []))
    old_links = previous.get("candidate_sources", {})
    observed_urls = {item["url"] for item in discovered_candidates(state)}
    links = {}
    if decision.candidate_sources.keys() - set(decision.subjects):
        raise InvalidAction("candidate_sources 的键必须与 subjects 的名称一致。")
    for subject in decision.subjects:
        url = decision.candidate_sources.get(subject) or old_links.get(subject)
        if url and (url in observed_urls or url == old_links.get(subject)):
            links[subject] = url
        elif subject not in old_subjects or url:
            raise InvalidAction(
                "请为每个新研究对象填写本次搜索或读取获得的候选 URL（candidate_sources）。"
            )
    return decision.model_copy(update={"candidate_sources": links})


class Runner:
    def __init__(self, store: Store, gateway: ModelGateway):
        self.store = store
        self.gateway = gateway
        self.web_tools = tool_registry()

    def conclude(
        self,
        lease: Lease,
        run: dict,
        state: dict,
        reason: str,
        status: str = "partial",
        stage: str = "report",
        error_code: str | None = None,
    ) -> None:
        findings, _ = select_findings(state, None)
        state["reason"] = reason
        if not findings:
            reason += " 没有已核验的研究发现，未生成报告。"
            state["reason"] = reason
        report = render_report(run, state, findings, [], reason=reason) if findings else None
        extra = {"error_code": error_code} if error_code else {}
        with suppress(LeaseLost):
            self.store.finish(
                lease, status, state, event(stage, f"run.{status}", reason, **extra), report
            )

    async def run(self, lease: Lease) -> None:
        spec = employee_spec()
        while True:
            run = self.store.get(lease.run_id)
            if run is None:
                return
            state = run["checkpoint"] or checkpoint()
            state.setdefault("employee", spec.model_dump())
            action = run["pending"]
            try:
                if time.time() >= run["deadline_at"]:
                    raise BudgetExceeded("wall_timeout")
                if action is None:
                    stalled = state["stalled"] >= MAX_STALLED
                    closing = self.closing(run, state)
                    budget = run["budget"]
                    usage = run["usage"]
                    decision_budget_spent = usage["steps"] >= budget["max_steps"]
                    last_model_call = budget["max_model_calls"] - usage["model_calls"] == 1
                    if self.can_synthesize(run, state) and (
                        state.get("synthesis_requested")
                        or stalled
                        or decision_budget_spent
                        or last_model_call
                    ):
                        trigger = (
                            "manual"
                            if state.get("synthesis_requested")
                            else ("stalled" if stalled else "budget_limit")
                        )
                        action = self.store.stage(lease, "synthesize", {"trigger": trigger})
                    elif stalled:
                        self.conclude(
                            lease,
                            run,
                            state,
                            "连续多步没有新增资料，已保存可验证部分。",
                            error_code="stalled",
                        )
                        return
                    else:
                        action = self.store.stage(
                            lease, "decide", {"closing": closing}, charge_decision=True
                        )
                elif (
                    action["kind"] == "decide"
                    and self.can_synthesize(run, state)
                    and run["budget"]["max_model_calls"] - run["usage"]["model_calls"] == 1
                ):
                    self.queue_synthesis(
                        lease, action, state, "为最终报告保留剩余模型请求。", trigger="budget_limit"
                    )
                    continue
                if action["kind"] == "decide":
                    if await self.decide(lease, run, state, action):
                        return
                elif action["kind"] == "synthesize":
                    await self.synthesize(lease, run, state, action)
                    return
                elif await self.execute(lease, run, state, action):
                    return
            except BudgetExceeded as exc:
                reason = {
                    "wall_timeout": "达到任务总时限。",
                    "max_steps": "达到决策次数上限。",
                    "max_model_calls": "达到模型请求上限。",
                    "max_tool_calls": "达到外部工具请求上限。",
                }.get(str(exc), "达到任务预算上限。")
                self.conclude(lease, run, state, reason, error_code=str(exc))
                return
            except LeaseLost:
                return
            except Exception as exc:
                LOGGER.error("Research run %s failed with %s", lease.run_id, type(exc).__name__)
                self.conclude(
                    lease,
                    run,
                    state,
                    "研究执行发生内部错误。",
                    "failed",
                    error_code=type(exc).__name__,
                )
                return

    @staticmethod
    def closing(run: dict, state: dict, *, pending_decision: bool = False) -> bool:
        budget, usage = run["budget"], run["usage"]
        remaining_steps = budget["max_steps"] - usage["steps"]
        return bool(
            state["plan"]
            and (
                remaining_steps <= (0 if pending_decision else 1)
                or budget["max_model_calls"] - usage["model_calls"] <= 1
            )
        )

    @staticmethod
    def timeout(run: dict) -> float:
        return max(0.001, min(60.0, run["deadline_at"] - time.time()))

    @staticmethod
    def can_synthesize(run: dict, state: dict, *, reserved: int = 0) -> bool:
        return bool(
            state.get("sources")
            and run["budget"]["max_model_calls"] - run["usage"]["model_calls"] > reserved
        )

    def queue_synthesis(
        self, lease: Lease, action: dict, state: dict, reason: str, *, trigger: str = "finish"
    ) -> None:
        state.pop("repair", None)
        self.store.commit(
            lease,
            action["id"],
            state,
            event("report", "report.synthesis_queued", reason, trigger=trigger),
            next_action={"kind": "synthesize", "payload": {"trigger": trigger}},
        )

    async def synthesize(self, lease: Lease, run: dict, state: dict, action: dict) -> None:
        if action["attempts"] >= MAX_ATTEMPTS:
            self.conclude(
                lease,
                run,
                state,
                "模型成稿达到尝试上限，已保留可核验内容。",
                error_code="max_attempts",
            )
            return
        action_id = action["id"]
        trigger = (action.get("payload") or {}).get("trigger", "finish")
        repair = state.get("synthesis_repair")
        attempt = self.store.begin(lease, action_id, "model")
        started = time.monotonic()
        try:
            timeout = self.timeout(run)
            async with asyncio.timeout(timeout):
                result = await synthesize_report(
                    run, state, self.gateway, timeout, repair=str(repair) if repair else None
                )
        except SynthesisError as exc:
            if (
                not repair
                and attempt < MAX_ATTEMPTS
                and run["budget"]["max_model_calls"] - run["usage"]["model_calls"] > 1
            ):
                state["synthesis_repair"] = str(exc)
                self.store.commit(
                    lease,
                    action_id,
                    state,
                    event("report", "report.repair", str(exc), error_code="synthesis_invalid"),
                    status="retry_wait",
                    retry_at=time.time(),
                )
                return
            self.conclude(lease, run, state, str(exc), error_code="synthesis_invalid")
            return
        except (ModelCallError, TimeoutError) as exc:
            if self.retry(lease, run, state, action, attempt, "report", exc):
                return
            self.conclude(
                lease,
                run,
                state,
                str(exc) or "模型成稿请求超时。",
                error_code=getattr(exc, "code", None) or "timeout",
            )
            return
        state.pop("synthesis_requested", None)
        state.pop("synthesis_repair", None)
        forced_reason = _FORCED_SYNTHESIS_REASONS.get(trigger)
        if result.truncated and forced_reason:
            reason = f"{forced_reason} 模型输出达到长度上限，已保存可追溯部分。"
        elif result.truncated:
            reason = "模型输出达到长度上限，已保存带引用的部分报告。"
        else:
            reason = forced_reason
        status = "partial" if (result.truncated or forced_reason) else "succeeded"
        state["reason"] = reason
        extra = {"usage": result.usage} if result.usage else {}
        self.store.commit(
            lease,
            action_id,
            state,
            event(
                "report",
                f"run.{status}",
                reason or "模型已依据已读资料生成 Markdown 报告。",
                model=result.model,
                mode="direct_markdown",
                trigger=trigger,
                duration_ms=round((time.monotonic() - started) * 1000),
                **extra,
            ),
            status=status,
            report=result.markdown,
        )

    async def decide(self, lease: Lease, run: dict, state: dict, action: dict) -> bool:
        action_id = action["id"]
        if action["attempts"] >= MAX_ATTEMPTS:
            self.conclude(lease, run, state, "模型请求达到尝试上限。", "failed", "model")
            return True
        attempt = self.store.begin(lease, action_id, "model")
        start = time.monotonic()
        closing = action["payload"]["closing"] or self.closing(run, state, pending_decision=True)
        repair = state.get("repair")
        finish_reason = None
        try:
            timeout = self.timeout(run)
            async with asyncio.timeout(timeout):
                result = await self.gateway.complete(
                    run["profile_id"],
                    messages(
                        run,
                        state,
                        state["employee"]["prompt"],
                        closing=closing,
                        repair=str(repair) if repair else None,
                    ),
                    timeout,
                    research_action=not state.get("text_mode", False),
                )
            model_name = result.model
            raw = result.raw or {}
            finish_reason = raw.get("finish_reason")
            usage = raw.get("usage") if isinstance(raw.get("usage"), dict) and raw.get("usage") else None
            decision = parse_action(result.text)
            allowed = allowed_actions(state, closing)
            if decision.kind not in allowed:
                raise InvalidAction(f"当前允许的动作：{', '.join(allowed)}。请按当前阶段执行。")
            if isinstance(decision, ToolCall) and decision.tool not in available_tools(state):
                raise InvalidAction(f"本阶段允许的工具：{', '.join(available_tools(state))}。")
            if isinstance(decision, RevisePlan):
                decision = ground_plan(state, decision)
        except InvalidAction as exc:
            feedback = str(exc)
            if finish_reason == "length":
                feedback = f"模型输出达到长度上限，请返回更短的完整动作。{feedback}"
            if self.can_synthesize(run, state, reserved=1) and (
                repair or run["budget"]["max_model_calls"] - run["usage"]["model_calls"] <= 2
            ):
                self.queue_synthesis(
                    lease,
                    action,
                    state,
                    f"动作校验未通过，改用已读资料成稿。{feedback}",
                    trigger="repair_fallback",
                )
                return False
            if not repair and attempt < MAX_ATTEMPTS:
                state["repair"] = feedback
                self.store.commit(
                    lease,
                    action_id,
                    state,
                    event(
                        "model",
                        "model.repair",
                        feedback,
                        error_code=exc.code,
                        validator_code=exc.code,
                        validator_issues=exc.issues,
                        finish_reason=finish_reason,
                    ),
                    status="retry_wait",
                    retry_at=time.time(),
                )
            else:
                status = "partial" if state["findings"] else "failed"
                self.conclude(
                    lease,
                    run,
                    state,
                    f"修正后的模型动作未通过校验。{feedback}",
                    status,
                    "model",
                    error_code=exc.code,
                )
            return True
        except (ModelCallError, TimeoutError) as exc:
            if getattr(exc, "code", None) == "model_format_request" and attempt < MAX_ATTEMPTS:
                state["text_mode"] = True
                self.store.commit(
                    lease,
                    action_id,
                    state,
                    event(
                        "model",
                        "model.format_fallback",
                        "当前模型端点拒绝 JSON Mode，改用文本输出和动作校验。",
                        error_code="model_format_request",
                    ),
                    status="retry_wait",
                    retry_at=time.time(),
                )
                return True
            if self.retry(lease, run, state, action, attempt, "model", exc):
                return True
            self.conclude(
                lease,
                run,
                state,
                str(exc) or "模型调用达到超时或重试上限。",
                "failed",
                "model",
                error_code=getattr(exc, "code", None) or "timeout",
            )
            return True
        state.pop("repair", None)
        usage_detail = {"usage": usage} if usage else {}
        self.store.commit(
            lease,
            action_id,
            state,
            event(
                "model",
                "model.decided",
                f"模型选择 {decision.kind}。",
                model=model_name,
                duration_ms=round((time.monotonic() - start) * 1000),
                finish_reason=finish_reason,
                **usage_detail,
            ),
            next_action={
                "kind": decision.kind,
                "payload": {**decision.model_dump(), "closing": closing},
            },
        )
        return False

    def retry(
        self,
        lease: Lease,
        run: dict,
        state: dict,
        action: dict,
        attempt: int,
        stage: str,
        exc: Exception,
    ) -> bool:
        if attempt >= MAX_ATTEMPTS or not (
            isinstance(exc, TimeoutError) or getattr(exc, "retryable", False)
        ):
            return False
        delay = max(
            2 ** (attempt - 1) + random.uniform(0, 0.25), getattr(exc, "retry_after", None) or 0
        )
        retry_at = time.time() + delay
        if retry_at >= run["deadline_at"]:
            return False
        error_code = getattr(exc, "code", None) or (
            "timeout" if isinstance(exc, TimeoutError) else "retryable_error"
        )
        self.store.commit(
            lease,
            action["id"],
            state,
            event(
                stage,
                "action.retry",
                str(exc) or "调用超时。",
                retry_at=retry_at,
                error_code=error_code,
            ),
            status="retry_wait",
            retry_at=retry_at,
        )
        return True

    async def execute(self, lease: Lease, run: dict, state: dict, action: dict) -> bool:
        payload = dict(action["payload"])
        closing = payload.pop("closing", False)
        decision = ACTION.validate_python(payload)
        action_id = action["id"]
        if isinstance(decision, Finish):
            self.store.begin(lease, action_id, None)
            return self.finish(lease, run, state, action_id, decision, closing)
        if isinstance(decision, RevisePlan):
            self.store.begin(lease, action_id, None)
            previous = state["plan"]
            try:
                plan = update_plan(state, decision)
                record(state, {"plan_version": plan["version"]}, progress=previous is None)
                detail = event(
                    "planning",
                    "plan.revised",
                    f"计划版本 {plan['version']} · {decision.reason}",
                    plan_version=plan["version"],
                    subjects=plan["subjects"],
                    candidate_sources=plan.get("candidate_sources", {}),
                )
            except ToolError as exc:
                record(state, {"error": str(exc), "operation": "revise_plan"})
                detail = event("planning", "plan.rejected", str(exc))
            self.store.commit(lease, action_id, state, detail)
            return False
        return await self.call_tool(lease, run, state, action, decision)

    async def call_tool(
        self, lease: Lease, run: dict, state: dict, action: dict, decision: ToolCall
    ) -> bool:
        tool_name = decision.tool
        action_id = action["id"]
        attempt = action["attempts"]
        start = time.monotonic()
        try:
            tool, args = self.web_tools.authorize(tool_name, decision.args, available_tools(state))
            cache_key = ""
            cached = None
            timeout = self.timeout(run)
            if tool_name == "web_search":
                cache_key = " ".join(args.query.lower().split())
                cached = state["searches"].get(cache_key)
            elif tool_name == "read_source":
                read_settings = source_read_settings(state)
                cache_key = _normalize_url_key(args.url)
                cached = state["sources"].get(
                    state["urls"].get(cache_key) or state["urls"].get(args.url)
                )
                web_source_count = sum(
                    not source.get("attachment_kind") for source in state["sources"].values()
                )
                if cached is None and web_source_count >= read_settings.max_sources:
                    raise ToolError(
                        "已达到本任务的资料读取上限。可以使用已读资料、保存发现或结束研究。",
                        code="source_limit",
                    )
                timeout = min(timeout, read_settings.timeout_seconds)
            if cached is None and action["attempts"] >= MAX_ATTEMPTS:
                raise ToolError("工具调用达到尝试上限，请尝试其他资料。")
            if (
                cached is None
                and tool.external
                and run["usage"]["tool_calls"] >= run["budget"]["max_tool_calls"]
            ):
                raise ToolError("外部工具预算已用完，可以整理已有证据。")
            attempt = self.store.begin(
                lease, action_id, "tool" if tool.external and cached is None else None
            )
            if cached is None:
                async with asyncio.timeout(timeout):
                    result = await tool.handle(args, state)
            else:
                result = cached
            progress = False
            evidence = {}
            if tool_name == "web_search":
                known = {
                    item["url"]
                    for outcome in state["searches"].values()
                    for item in outcome["results"]
                }
                state["searches"][cache_key] = result
                progress = any(item["url"] not in known for item in result["results"])
                message = f"搜索返回 {len(result['results'])} 个候选来源。"
                info = {"query": args.query, **result}
                evidence = {
                    "query": args.query,
                    "effective_query": result.get("effective_query", args.query),
                    "candidate_count": len(result["results"]),
                }
            elif tool_name == "read_source":
                content_hash = result.get("content_hash")
                duplicate = (
                    next(
                        (
                            existing
                            for existing in state["sources"].values()
                            if existing.get("content_hash") == content_hash
                            and not existing.get("attachment_kind")
                            and existing["id"] != result["id"]
                        ),
                        None,
                    )
                    if cached is None and content_hash
                    else None
                )
                if duplicate is not None:
                    state["urls"][cache_key] = duplicate["id"]
                    state["urls"][_normalize_url_key(result["url"])] = duplicate["id"]
                    progress = False
                    message = f"内容与已读取的 {duplicate['title']} 相同，已复用来源 {duplicate['id']}。"
                    info = {
                        "source_id": duplicate["id"],
                        "url": duplicate["url"],
                        "title": duplicate["title"],
                        "cached": True,
                        "requested_url": args.url,
                    }
                    evidence = {
                        "source_id": duplicate["id"],
                        "source_url": duplicate["url"],
                        "duplicate_url": result["url"],
                    }
                else:
                    progress = result["id"] not in state["sources"]
                    state["sources"][result["id"]] = result
                    state["urls"][cache_key] = result["id"]
                    state["urls"][_normalize_url_key(result["url"])] = result["id"]
                    prefix = "已复用缓存" if cached is not None else "已读取"
                    message = f"{prefix} {result['title']}。"
                    info = {
                        "source_id": result["id"],
                        "url": result["url"],
                        "title": result["title"],
                        "cached": cached is not None,
                        "requested_url": args.url,
                    }
                    evidence = {"source_id": result["id"], "source_url": result["url"]}
            elif tool_name == "search_source":
                source = state["sources"][result["source_id"]]
                known = {excerpt["id"] for excerpt in source["excerpts"]}
                new = [excerpt for excerpt in result["matches"] if excerpt["id"] not in known]
                source["excerpts"].extend(new)
                progress = bool(new)
                message = f"在已读正文中找到 {len(result['matches'])} 段匹配证据。"
                info = {"query": args.query, **result}
            elif tool_name == "save_findings":
                new_findings = [
                    item for item in result["findings"] if item["id"] not in state["findings"]
                ]
                state["findings"].update({item["id"]: item for item in new_findings})
                progress = bool(new_findings)
                message = f"已保存 {len(new_findings)} 条新发现。"
                if result["errors"]:
                    message += f" {len(result['errors'])} 条发现未通过证据校验。"
                info = {
                    "saved_finding_ids": [item["id"] for item in new_findings],
                    "errors": result["errors"],
                }
            else:
                progress = result["id"] not in state["findings"]
                state["findings"][result["id"]] = result
                message = f"已保存 {result['subject']} · {result['dimension']} 的研究发现。"
                info = {"finding_id": result["id"], "claim": result["claim"]}
            record(state, {"tool": tool_name, **info}, progress=progress)
            self.store.commit(
                lease,
                action_id,
                state,
                event(
                    "tool",
                    "tool.completed",
                    message,
                    tool=tool_name,
                    duration_ms=round((time.monotonic() - start) * 1000),
                    **evidence,
                ),
            )
        except (ToolError, TimeoutError) as exc:
            if self.retry(lease, run, state, action, attempt, "tool", exc):
                return True
            reason = str(exc) or "工具调用超时。"
            error_code = getattr(exc, "code", None) or (
                "timeout" if isinstance(exc, TimeoutError) else "tool_error"
            )
            if getattr(exc, "fatal", False):
                self.conclude(lease, run, state, reason, "failed", "tool", error_code=error_code)
                return True
            observation = {"tool": tool_name, "error": reason}
            if tool_name == "read_source" and isinstance(decision.args.get("url"), str):
                attempted_url = decision.args["url"][:1024]
                observation["attempted_url"] = attempted_url
                if error_code == "host_not_allowed":
                    host = (urlsplit(attempted_url).hostname or "").lower().rstrip(".")
                    blocked = state.setdefault("blocked_hosts", [])
                    if host and host not in blocked and len(blocked) < 16:
                        blocked.append(host)
            if tool_name == "web_search" and isinstance(decision.args.get("query"), str):
                observation["query"] = decision.args["query"][:350]
            record(state, observation)
            self.store.commit(
                lease,
                action_id,
                state,
                event("tool", "tool.error", reason, tool=tool_name, error_code=error_code),
            )
        return False

    def finish(
        self, lease: Lease, run: dict, state: dict, action_id: str, decision: Finish, closing: bool
    ) -> bool:
        selected, invalid = select_findings(state, decision.selected_finding_ids)
        missing = missing_cells(state, selected)
        conclusions, conclusion_issues = validate_conclusions(state, selected, decision.conclusions)
        incomplete = bool(invalid or missing or conclusion_issues)
        observations = state["observations"]
        repeated = bool(observations and observations[-1].get("operation") == "finish")
        target = min(3, len(state["plan"]["subjects"]))
        has_report_material = len(state["sources"]) >= max(2, target)
        if (
            incomplete
            and (closing or repeated or has_report_material)
            and self.can_synthesize(run, state)
        ):
            self.queue_synthesis(
                lease, {"id": action_id}, state, "使用完整已读资料撰写报告，并说明证据缺口。"
            )
            return False
        if incomplete and not closing:
            record(
                state,
                {
                    "missing": missing,
                    "invalid_finding_ids": invalid,
                    "conclusion_issues": conclusion_issues,
                    "operation": "finish",
                },
            )
            self.store.commit(
                lease,
                action_id,
                state,
                event(
                    "report",
                    "report.incomplete",
                    "证据覆盖或结论引用未通过成稿校验，已反馈给模型。",
                    missing=missing,
                    conclusion_issues=conclusion_issues,
                ),
            )
            return False
        partial = incomplete
        reason = None
        if partial:
            selected, _ = select_findings(state, None)
            reason = "部分证据或对比结论未通过成稿校验，已保留可引用的内容。"
        if not selected:
            reason = "没有已核验的研究发现，未生成报告。"
        report = (
            render_report(
                run,
                state,
                selected,
                decision.open_questions,
                reason=reason,
                conclusions=conclusions,
            )
            if selected
            else None
        )
        state["conclusions"] = [item.model_dump() for item in conclusions]
        state["reason"] = reason
        status = "partial" if partial or not selected else "succeeded"
        self.store.commit(
            lease,
            action_id,
            state,
            event("report", f"run.{status}", reason or "Markdown 报告已生成。"),
            status=status,
            report=report,
        )
        return True
