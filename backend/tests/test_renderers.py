from app.tools import TOOLS

def test_matplotlib_renderer_returns_bytes():
    data = {"x": [1, 2, 3], "y": [4, 5, 6]}
    result = TOOLS["matplotlib"](data)
    assert isinstance(result, bytes)

def test_plotly_renderer_returns_bytes():
    data = {"x": [1, 2, 3], "y": [4, 5, 6]}
    result = TOOLS["plotly"](data)
    assert isinstance(result, bytes)