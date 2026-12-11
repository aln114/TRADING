"""Start the web UI:  python -m webui [--port 8780] [--engine-port 8765]

Then open the link the engine printed (http://127.0.0.1:8780/#token=...).
"""
import argparse

import uvicorn

from webui.server import create_ui_app


def main() -> None:
    p = argparse.ArgumentParser(prog="python -m webui", description="Scalper paper-trading dashboard")
    p.add_argument("--port", type=int, default=8780)
    p.add_argument("--engine-port", type=int, default=8765)
    a = p.parse_args()
    print(f"Web UI: http://127.0.0.1:{a.port}/  (engine on 127.0.0.1:{a.engine_port})")
    uvicorn.run(create_ui_app(port=a.port, engine_port=a.engine_port),
                host="127.0.0.1", port=a.port, log_level="warning", access_log=False)


if __name__ == "__main__":
    main()
