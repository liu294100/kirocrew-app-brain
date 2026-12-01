"""Read GitLab tokens without changing brain-kit's public API."""

from __future__ import annotations

import os
from typing import Any

from . import secure


def read(rest: Any, env_name: str = "GITLAB_TOKEN", *, file_env: str = "BRAIN_GITLAB_TOKEN_FILE",
         default_file: str | None = None) -> str:
    """Read a token with brain-kit's signature and Windows ACL semantics.

    POSIX delegates unchanged to ``brainkit.rest.read_token``.  Windows preserves
    ``env_name`` and ``file_env`` then checks the selected file with the app's ACL
    helper instead of treating inert POSIX mode bits as permission evidence.
    """
    default = default_file or rest.DEFAULT_TOKEN_FILE
    if os.name != "nt":
        return str(rest.read_token(env_name, file_env, default) or "")
    token = os.environ.get(env_name, "").strip()
    if token:
        return token
    path = os.path.expanduser(os.environ.get(file_env) or default)
    try:
        return secure.read_private(path)
    except PermissionError as exc:
        raise rest.BrainError("%s is readable by other Windows users" % path) from exc
