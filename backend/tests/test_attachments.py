import base64
import json
from io import BytesIO
from zipfile import ZipFile

from fastapi.testclient import TestClient
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from app.api import research_routes
from app.core.config import settings
from app.employees.deep_researcher.synthesis import synthesize_report
from app.harness.context_manager import available_tools, discovered_candidates, messages
from app.infra.artifacts.attachments import prepare_attachment
from app.infra.gateway.model_gateway import ModelCallError
from app.infra.state.sqlite import Store
from app.main import create_app
from app.providers.base import ModelCompletion

PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+WvS8AAAAASUVORK5CYII="
)


def _upload(client, files, **overrides):
    return client.post(
        "/api/research/runs/with-files",
        data={
            "payload": json.dumps(
                {"task": "阅读附件并查证公开证据。", "profile_id": "stepfun", **overrides}
            )
        },
        files=[("files", (name, data)) for name, data in files],
    )


async def test_upload_evidence_keeps_initial_search_required(tmp_path, monkeypatch):
    db = tmp_path / "attachments.sqlite3"
    monkeypatch.setattr(settings, "research_db_path", db)
    monkeypatch.setattr(settings, "stepfun_api_key", "testing-only")

    class Gateway:
        def __init__(self, path):
            assert path == db

        async def complete(self, profile, request, timeout, *, research_action=False):
            assert profile == "stepfun"
            if isinstance(request[-1].content, list):
                assert not research_action
                assert request[-1].content[1]["image_url"] == {
                    "url": f"data:image/png;base64,{base64.b64encode(PNG).decode()}",
                    "detail": "high",
                }
                return ModelCompletion("图示编号 73641", "step-5")
            evidence = json.loads(request[-1].content)["已读资料"]
            assert [item["title"] for item in evidence] == ["brief.md", "diagram.png"]
            assert evidence[1]["text"] == "图示编号 73641"
            return ModelCompletion("## 结论\n图示编号为 73641 [S2]。", "step-5")

    gateway = Gateway(db)
    monkeypatch.setattr(research_routes, "ModelGateway", Gateway)
    client = TestClient(create_app())
    result = _upload(client, [("brief.md", b"Review the diagram."), ("diagram.png", PNG)])
    assert result.status_code == 202, result.text
    public = result.json()
    assert public["attachments"] == [
        {"name": "brief.md", "kind": "document", "size": 19},
        {"name": "diagram.png", "kind": "image", "size": len(PNG)},
    ]
    assert public["usage"]["model_calls"] == 1

    run = Store(db).get(public["id"])
    state = run["checkpoint"]
    assert available_tools(state) == ["web_search"]
    assert discovered_candidates(state) == []
    context = json.loads(messages(run, state, "role", closing=False, repair=None)[-1].content)
    assert context["source_read_budget"]["read_count"] == 0
    titles = {source["title"] for source in context["input_attachments"]}
    assert titles == {"brief.md", "diagram.png"}
    assert "data:image" not in json.dumps(state)

    run_url = f"/api/research/runs/{run['id']}"
    assert client.get(run_url).json()["attachments"] == public["attachments"]
    sources = client.get(f"{run_url}/progress").json()["sources"]
    assert sources[1]["excerpts"] == [{"id": "e1", "text": "图示编号 73641"}]
    assert client.get(f"{run_url}/events").json()[-1]["type"] == "attachments.prepared"
    report = await synthesize_report(run, state, gateway, 30)
    assert "[S2] diagram.png（用户附件，图片识读）" in report.markdown
    assert "attachment:" not in report.markdown


def test_rejects_unreadable_upload_and_model_rejection_without_queuing(tmp_path, monkeypatch):
    db = tmp_path / "rejected.sqlite3"
    monkeypatch.setattr(settings, "research_db_path", db)
    monkeypatch.setattr(settings, "stepfun_api_key", "testing-only")

    class Gateway:
        def __init__(self, path):
            pass

        async def complete(self, *args):
            raise ModelCallError("bad request", status_code=400)

    monkeypatch.setattr(research_routes, "ModelGateway", Gateway)
    client = TestClient(create_app())
    result = _upload(client, [("wrong.png", b"unreadable")])
    assert result.status_code == 422
    assert "图片格式" in result.json()["detail"]
    result = _upload(client, [("diagram.png", PNG)])
    assert result.status_code == 422
    assert "支持图片理解" in result.json()["detail"]
    result = _upload(client, [("brief.txt", b"123456789")], budget={"max_steps": 1})
    assert result.status_code == 202, result.text
    monkeypatch.setattr(research_routes, "MAX_FILE_BYTES", 8)
    result = _upload(client, [("brief.txt", b"123456789")])
    assert result.status_code == 413
    assert len(Store(db).list_runs()) == 1


def test_word_and_pdf_document_bytes_yield_real_text():
    word = BytesIO()
    with ZipFile(word, "w") as archive:
        archive.writestr(
            "word/document.xml",
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            "<w:body><w:p><w:r><w:t>Portable evidence.</w:t></w:r></w:p></w:body></w:document>",
        )
    assert prepare_attachment("test.docx", word.getvalue()).text == "Portable evidence."

    writer = PdfWriter()
    page = writer.add_blank_page(width=400, height=400)
    page[NameObject("/Resources")] = DictionaryObject(
        {
            NameObject("/Font"): DictionaryObject(
                {
                    NameObject("/F1"): DictionaryObject(
                        {
                            NameObject("/Type"): NameObject("/Font"),
                            NameObject("/Subtype"): NameObject("/Type1"),
                            NameObject("/BaseFont"): NameObject("/Helvetica"),
                        }
                    )
                }
            )
        }
    )
    stream = DecodedStreamObject()
    stream.set_data(b"BT /F1 12 Tf 40 40 Td (Portable evidence.) Tj ET")
    page.replace_contents(stream)
    output = BytesIO()
    writer.write(output)
    assert "Portable evidence." in prepare_attachment("test.pdf", output.getvalue()).text
