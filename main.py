"""Entry point — CLI or web server."""

import sys


def main():
    # python main.py serve [--host X] [--port Y] [--reload]
    if len(sys.argv) > 1 and sys.argv[1] == "serve":
        import argparse
        import uvicorn
        from codebrain.web.app import create_app

        p = argparse.ArgumentParser(prog="codebrain serve")
        p.add_argument("--host", default="127.0.0.1")
        p.add_argument("--port", type=int, default=8000)
        p.add_argument("--reload", action="store_true")
        args = p.parse_args(sys.argv[2:])

        print(f"🧠 CodeBrain Web  →  http://{args.host}:{args.port}")
        uvicorn.run(
            "codebrain.web.app:create_app",
            factory=True,
            host=args.host,
            port=args.port,
            reload=args.reload,
        )
    else:
        from codebrain.cli import main as cli_main
        cli_main()


if __name__ == "__main__":
    main()
