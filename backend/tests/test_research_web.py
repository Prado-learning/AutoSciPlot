import pytest

from app.infra.tools.web import github_document_request, github_search_params


def test_repository_and_document_urls_keep_canonical_repository_identity():
    root = github_document_request("https://github.com/project-org/example-harness/")
    document = github_document_request(
        "https://github.com/project-org/example-harness/blob/v2.0/docs/architecture.md"
    )

    assert root == (
        "https://api.github.com/repos/project-org/example-harness/readme",
        {},
        "project-org/example-harness README",
    )
    assert document == (
        "https://api.github.com/repos/project-org/example-harness/contents/docs/architecture.md",
        {"ref": "v2.0"},
        "project-org/example-harness docs/architecture.md",
    )


@pytest.mark.parametrize(
    "url",
    [
        "https://example.org/owner/project",
        "https://github.com/owner/project/releases",
        "https://github.com/owner/project/blob/main/../architecture.md",
        "https://github.com/owner/project/blob/main/%2e%2e/architecture.md",
    ],
)
def test_unrelated_or_unsafe_paths_do_not_build_contents_requests(url):
    assert github_document_request(url) is None


def test_natural_language_repository_query_retains_topic_terms():
    assert github_search_params("project harness agent framework github architecture") == {
        "q": "project harness",
        "per_page": 6,
        "sort": "stars",
        "order": "desc",
    }
    assert (
        github_search_params("agent harness framework runtime architecture")["q"] == "agent harness"
    )


@pytest.mark.parametrize("query", ["tools in:name org:project-org", '"agent harness"', "repo-slug"])
def test_explicit_searches_and_exact_slugs_are_preserved(query):
    assert github_search_params(query) == {"q": query, "per_page": 6}


@pytest.mark.parametrize(
    "query", ["project-org/agent-repo", "https://github.com/project-org/agent-repo.git"]
)
def test_exact_repository_reference_becomes_a_name_and_owner_filter(query):
    assert github_search_params(query) == {"q": "agent-repo in:name org:project-org", "per_page": 6}
