# Matplotlib
import matplotlib.pyplot as plt
import io

def render_matplotlib(data, output_format="svg"):
    fig, ax = plt.subplots()
    ax.plot(data["x"], data["y"])
    buf = io.BytesIO()
    fig.savefig(buf, format=output_format)
    buf.seek(0)
    return buf.getvalue()