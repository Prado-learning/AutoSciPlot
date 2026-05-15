# Plotly
import plotly.express as px

def render_plotly(data, output_format="svg"):
    fig = px.line(x=data["x"], y=data["y"])
    return fig.to_image(format=output_format)