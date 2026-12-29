"""A link to a private paper as the server itself would hand it out (requests may not name a file without one)."""
from backend.services.private_files import key_for


def paper(n: int) -> str:
    return f"/api/uploads/media/{n}?k={key_for(n)}"
