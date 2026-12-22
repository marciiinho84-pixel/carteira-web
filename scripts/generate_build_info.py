"""
generate_build_info.py — Roda no build da imagem Docker (backend).

Grava /app/build_info.json com o commit da imagem, recebido por build args
(ver .github/workflows/deploy.yml). Usado por GET /api/status/deploy para
conferir de fora, sem SSH, que a VM está na versão do GitHub.
"""
import json
import os
from datetime import datetime, timezone


def main() -> None:
    info = {
        "git_commit_hash": os.environ.get("GIT_COMMIT_HASH", "desconhecido"),
        "git_commit_date": os.environ.get("GIT_COMMIT_DATE", "desconhecida"),
        "git_commit_message": os.environ.get("GIT_COMMIT_MESSAGE", ""),
        "build_time": datetime.now(timezone.utc).isoformat(),
    }
    with open("/app/build_info.json", "w") as f:
        json.dump(info, f)


if __name__ == "__main__":
    main()
