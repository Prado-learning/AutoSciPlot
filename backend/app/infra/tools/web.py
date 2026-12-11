import hashlib
import json
import re
from datetime import UTC, datetime
from urllib.parse import urlsplit, urlunsplit

import httpx
from bs4 import BeautifulSoup

from app.core.config import settings
from app.infra.tools.registry import ToolError
from app.models.research import ReadArgs, SearchArgs

BRAVE_URL = "https://api.search.brave.com/res/v1/web/search"
GITHUB_API = "https://api.github.com"
GITHUB_URL = f"{GITHUB_API}/search/repositories"
GITHUB_HEADERS = {"Accept": "application/vnd.github+json", "User-Agent": "AutoSciPlot-Research"}
GITHUB_RAW_HEADERS = {**GITHUB_HEADERS, "Accept": "application/vnd.github.raw+json"}
GITHUB_COMPONENT = re.compile(r"[A-Za-z0-9_.-]+\Z")
GITHUB_REPO_REFERENCE = re.compile(
    r"(?:^|\s)(?:https://github\.com/)?([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)(?=\s|/$|$)"
)
GITHUB_QUERY_FILLER = frozenset(
    {
        "architecture",
        "architectures",
        "best",
        "compare",
        "comparison",
        "context",
        "docs",
        "documentation",
        "example",
        "examples",
        "framework",
        "frameworks",
        "github",
        "guide",
        "list",
        "mainstream",
        "official",
        "open",
        "open-source",
        "opensource",
        "overview",
        "permission",
        "permissions",
        "repository",
        "repositories",
        "runtime",
        "source",
        "state",
        "system",
        "systems",
        "tool",
        "tools",
        "top",
        "tutorial",
    }
)
NON_REPO_HYPHEN_PHRASES = frozenset(
    {
        "end-to-end",
        "human-in-the-loop",
        "long-running",
        "multi-agent",
        "open-source",
        "out-of-the-box",
        "real-time",
        "state-of-the-art",
        "step-by-step",
    }
)
DOCUMENT_SUFFIXES = (
    ".md",
    ".markdown",
    ".mdx",
    ".rst",
    ".txt",
    ".adoc",
    ".py",
    ".ts",
    ".tsx",
    ".js",
    ".jsx",
    ".go",
    ".rs",
    ".yaml",
    ".yml",
    ".toml",
    ".json",
)
MAX_BYTES = 1_500_000


def _github_headers(*, raw: bool = False) -> dict[str, str]:
    headers = dict(GITHUB_RAW_HEADERS if raw else GITHUB_HEADERS)
    if settings.github_token:
        headers["Authorization"] = f"Bearer {settings.github_token}"
    return headers


def source_url(url: str, *, redirect: bool = False) -> str:
    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
        if (
            parts.scheme != "https"
            or not host
            or parts.username
            or parts.password
            or parts.port not in (None, 443)
            or any(char.isspace() or char in "\\<>" for char in url)
        ):
            raise ValueError
    except ValueError as exc:
        raise ToolError("资料地址必须是标准的公开 HTTPS URL。", code="invalid_url") from exc
    if host not in settings.research_source_hosts:
        prefix = "资料重定向至" if redirect else "资料地址使用"
        raise ToolError(
            f"{prefix}未配置的域名 {host[:120]}。请选择允许的官方文档或公开仓库。",
            code="host_not_allowed",
        )
    return urlunsplit(("https", host, parts.path or "/", parts.query, ""))


async def get(client: httpx.AsyncClient, url: str, *, params=None, headers=None, source=False):
    try:
        async with client.stream("GET", url, params=params, headers=headers) as response:
            retry_after = response.headers.get("Retry-After", "")
            retry_after = min(float(retry_after), 3600) if retry_after.isdigit() else None
            status = response.status_code
            if source and status in (301, 302, 303, 307, 308) and "location" in response.headers:
                return b"", "", str(response.url.join(response.headers["location"]))
            limited = status == 403 and response.headers.get("X-RateLimit-Remaining") == "0"
            reset = response.headers.get("X-RateLimit-Reset", "")
            if limited and retry_after is None and reset.isdigit():
                retry_after = max(1, min(3600, float(reset) - datetime.now(UTC).timestamp()))
            if status == 429 or status >= 500 or limited:
                raise ToolError(
                    f"资料服务暂时不可用（HTTP {status}）。",
                    retryable=True,
                    retry_after=retry_after,
                    code="rate_limited" if (status == 429 or limited) else f"http_{status}",
                )
            if status >= 300:
                raise ToolError(
                    f"资料服务返回 HTTP {status}。",
                    fatal=not source and status in (401, 403) and url == BRAVE_URL,
                    code=f"http_{status}",
                )
            chunks = bytearray()
            async for chunk in response.aiter_bytes():
                chunks.extend(chunk)
                if len(chunks) > MAX_BYTES:
                    raise ToolError("资料超过单页读取上限。", code="source_too_large")
            return bytes(chunks), response.headers.get("content-type", ""), None
    except httpx.RequestError as exc:
        raise ToolError("资料服务连接超时或失败。", retryable=True, code="network_error") from exc


def github_search_params(query: str) -> dict:
    params = {"q": query, "per_page": 6}
    if '"' in query or re.search(r"(?:^|\s)(?!https?:)[\w-]+:", query):
        return params
    if match := GITHUB_REPO_REFERENCE.search(query):
        owner, slug = match.groups()
        if slug.endswith(".git"):
            slug = slug[:-4]
        params["q"] = f"{slug} in:name org:{owner}"
        return params
    words = re.findall(r"[\w.-]+", query)
    if len(words) < 2:
        return params
    slug = next(
        (
            word
            for word in words
            if word.count("-") >= 2 and word.casefold() not in NON_REPO_HYPHEN_PHRASES
        ),
        None,
    )
    if slug:
        params["q"] = f"{slug} in:name"
        return params
    if len(words) > 3:
        filler = GITHUB_QUERY_FILLER | NON_REPO_HYPHEN_PHRASES
        meaningful = [word for word in words if word.casefold() not in filler]
        params["q"] = " ".join((meaningful or words)[:2])
    params["sort"] = "stars"
    params["order"] = "desc"
    return params


async def web_search(args: SearchArgs, state: dict) -> dict:
    key = settings.brave_search_api_key
    if not key and re.search(r"(?:^|\s)site:", args.query, flags=re.IGNORECASE):
        raise ToolError(
            "当前只搜索 GitHub 仓库。请用仓库短名和 org: 过滤，或直接用 read_source 打开允许的官方文档地址。"
        )
    params = (
        {"q": args.query, "count": 6, "text_decorations": "false"}
        if key
        else github_search_params(args.query)
    )
    async with httpx.AsyncClient(timeout=15, trust_env=False, follow_redirects=False) as client:
        if key:
            body, _, _ = await get(
                client,
                BRAVE_URL,
                params=params,
                headers={"X-Subscription-Token": key, "Accept": "application/json"},
            )
        else:
            body, _, _ = await get(
                client,
                GITHUB_URL,
                params=params,
                headers=_github_headers(),
            )
    try:
        data = json.loads(body)
        if key:
            rows = data.get("web", {}).get("results", [])
        else:
            rows = data.get("items", [])
        results = []
        for row in rows[:6]:
            try:
                url = source_url(row.get("url" if key else "html_url", ""))
            except ToolError:
                continue
            result = {
                "url": url,
                "title": str(row.get("title" if key else "full_name") or url)[:240],
                "snippet": str(row.get("description") or "")[:500],
            }
            if not key:
                result["repository"] = {
                    "owner": (row.get("owner") or {}).get("login"),
                    "stars": row.get("stargazers_count"),
                    "updated_at": row.get("updated_at"),
                    "pushed_at": row.get("pushed_at"),
                    "website": str(row.get("homepage") or "")[:400],
                    "branch": row.get("default_branch"),
                    "fork": row.get("fork"),
                    "archived": row.get("archived"),
                }
            results.append(result)
    except (ValueError, TypeError, AttributeError) as exc:
        raise ToolError("搜索端点响应格式异常。", retryable=True) from exc
    return {
        "results": results,
        "backend": "brave" if key else "github",
        "effective_query": params["q"],
    }


def source_excerpts(text: str, *, minimum_length: int = 20) -> list[dict[str, str]]:
    excerpts = []
    for line in text.split("\n\n"):
        for offset in range(0, len(line), 650):
            part = line[offset : offset + 650].strip()
            if len(part) >= minimum_length:
                excerpts.append({"id": f"e{len(excerpts) + 1}", "text": part})
    return excerpts


def make_source(url: str, title: str, paragraphs: list[str]) -> dict:
    text = "\n\n".join(paragraphs)[:24000].strip()
    if len(text) < 25:
        raise ToolError("页面没有可用正文，请选择其他来源。")
    content_hash = hashlib.sha256(text.encode()).hexdigest()
    source_hash = hashlib.sha256(f"{url}\n{content_hash}".encode()).hexdigest()
    excerpts = source_excerpts(text)
    if not excerpts:
        raise ToolError("页面正文过短，无法提取引用片段。")
    return {
        "id": f"s-{source_hash[:16]}",
        "url": url,
        "title": title[:240],
        "fetched_at": datetime.now(UTC).isoformat(),
        "content_hash": content_hash,
        "excerpts": excerpts[:24],
        "text": text,
    }


def github_document_request(url: str) -> tuple[str, dict, str] | None:
    parts = urlsplit(url)
    if parts.hostname != "github.com":
        return None
    path = parts.path.strip("/").split("/")
    if len(path) < 2 or any(
        component in (".", "..") or not GITHUB_COMPONENT.fullmatch(component) for component in path
    ):
        return None

    repository = "/".join(path[:2])
    api = f"{GITHUB_API}/repos/{repository}"
    if len(path) == 2:
        return f"{api}/readme", {}, f"{repository} README"
    if len(path) >= 5 and path[2] == "blob" and path[-1].lower().endswith(DOCUMENT_SUFFIXES):
        document = "/".join(path[4:])
        return f"{api}/contents/{document}", {"ref": path[3]}, f"{repository} {document}"
    return None


async def read_github_document(client: httpx.AsyncClient, url: str) -> dict | None:
    request = github_document_request(url)
    if request is None:
        return None
    endpoint, params, title = request
    try:
        body, mime, redirect = await get(
            client, endpoint, params=params, headers=_github_headers(raw=True), source=True
        )
        if redirect or not mime.startswith(("application/vnd.github.raw", "text/")):
            return None
        paragraphs = re.split(r"\n\s*\n", body.decode("utf-8", errors="replace"))
        return make_source(url, title, paragraphs)
    except ToolError:
        # The public GitHub page remains an independent fallback when Contents is unavailable.
        return None


async def read_source(args: ReadArgs, state: dict) -> dict:
    url = source_url(args.url)
    async with httpx.AsyncClient(timeout=15, trust_env=False, follow_redirects=False) as client:
        document = await read_github_document(client, url)
        if document is not None:
            return document
        for _ in range(4):
            body, mime, redirect = await get(client, url, source=True)
            if redirect is None:
                break
            url = source_url(redirect, redirect=True)
        else:
            raise ToolError("页面重定向次数超限。")
    if mime.startswith("text/html"):
        page = BeautifulSoup(body, "html.parser")
        title = page.title.get_text(" ", strip=True) if page.title else url
        article = page.find("article") or page.find("main") or page
        for node in article.select("script, style, noscript, nav, footer, svg"):
            node.decompose()
        elements = article.find_all(["h1", "h2", "h3", "p", "li", "pre", "td"])
        paragraphs = [node.get_text(" ", strip=True) for node in elements]
        if not paragraphs:
            paragraphs = list(article.stripped_strings)
    elif mime.startswith("text/plain") or mime.startswith("text/markdown"):
        title = url
        paragraphs = re.split(r"\n\s*\n", body.decode("utf-8", errors="replace"))
    else:
        raise ToolError("当前读取工具支持 HTML 和纯文本资料。", code="unsupported_content_type")
    return make_source(url, title, [value for value in paragraphs if value.strip()])
