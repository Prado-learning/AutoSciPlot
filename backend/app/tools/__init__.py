"""Agent tools."""
from .matplotlib_renderer import render_matplotlib
from .plotly_renderer import render_plotly

TOOLS = {}
TOOLS["matplotlib"] = render_matplotlib
TOOLS["plotly"] = render_plotly