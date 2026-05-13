import pytest

from app.agents.research_figure_agent import ResearchFigureAgent
from app.models.schemas import FigureRequest, ProviderName


@pytest.mark.asyncio
async def test_mock_agent_returns_svg_artifact() -> None:
    agent = ResearchFigureAgent()
    request = FigureRequest(
        prompt="Create a three-panel figure showing model performance over time.",
        provider=ProviderName.MOCK,
    )

    response = await agent.run(request)

    assert response.provider == ProviderName.MOCK
    assert response.artifacts
    assert response.artifacts[0].mime_type == "image/svg+xml"
    assert "<svg" in response.artifacts[0].content
