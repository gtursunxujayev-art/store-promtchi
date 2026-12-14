"""Files kept in the database in chunks of at most `chunk_bytes` (256 KB) per row.

The admin panel uploads a file in three steps, each request well under 512 KB:
start (name, type, size, SHA-256) -> one PUT per chunk -> finish (the hash is checked).
Downloads stream the chunks one by one, so a large file never sits in memory whole.
"""

import hashlib
import uuid
from collections.abc import AsyncIterator

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from .models import FileChunk, StoredFile

IMAGE_TYPES = ("image/png", "image/jpeg", "image/webp", "image/gif")


class FileError(Exception):
    pass


def safe_name(name: str) -> str:
    keep = "".join(c for c in name if c.isprintable() and c not in '\\/:*?"<>|').strip(" .")
    return (keep or "file")[:200]


async def start(
    session: AsyncSession,
    filename: str,
    content_type: str,
    size: int,
    sha256: str,
    is_public: bool,
    chunk_bytes: int,
    max_bytes: int,
) -> StoredFile:
    if not 0 < size <= max_bytes:
        raise FileError(f"size must be 1 to {max_bytes} bytes")
    sha = sha256.lower()
    if len(sha) != 64 or any(c not in "0123456789abcdef" for c in sha):
        raise FileError("sha256 must be 64 hex characters")
    ctype = (content_type or "application/octet-stream").split(";")[0].strip().lower()[:127]
    if is_public and ctype not in IMAGE_TYPES:
        raise FileError("public files must be PNG, JPEG, WebP or GIF images")
    f = StoredFile(
        id=uuid.uuid4().hex,
        filename=safe_name(filename),
        content_type=ctype,
        size_bytes=size,
        sha256=sha,
        is_public=is_public,
        status="uploading",
        chunk_count=-(-size // chunk_bytes),
    )
    session.add(f)
    await session.flush()
    return f


async def put_chunk(
    session: AsyncSession, f: StoredFile, seq: int, data: bytes, chunk_bytes: int
) -> None:
    if f.status != "uploading":
        raise FileError("this upload is finished")
    if not 0 <= seq < f.chunk_count:
        raise FileError(f"chunk number must be 0 to {f.chunk_count - 1}")
    last = seq == f.chunk_count - 1
    want = f.size_bytes - seq * chunk_bytes if last else chunk_bytes
    if len(data) != want:
        raise FileError(f"chunk {seq} must be {want} bytes, got {len(data)}")
    # A repeated chunk (a retry) replaces the first one.
    await session.execute(delete(FileChunk).where(FileChunk.file_id == f.id, FileChunk.seq == seq))
    session.add(FileChunk(file_id=f.id, seq=seq, data=data))
    await session.flush()


async def finish(session: AsyncSession, f: StoredFile) -> StoredFile:
    if f.status == "ready":
        return f
    have = await session.scalar(select(func.count()).where(FileChunk.file_id == f.id))
    if have != f.chunk_count:
        raise FileError(f"{f.chunk_count - (have or 0)} chunks are still missing")
    digest = hashlib.sha256()
    seqs = (
        await session.scalars(
            select(FileChunk.seq).where(FileChunk.file_id == f.id).order_by(FileChunk.seq)
        )
    ).all()
    for seq in seqs:
        digest.update(await chunk_data(session, f.id, seq))
    if digest.hexdigest() != f.sha256:
        raise FileError("the file's SHA-256 does not match; upload it again")
    f.status = "ready"
    await session.flush()
    return f


async def chunk_data(session: AsyncSession, file_id: str, seq: int) -> bytes:
    return (
        await session.scalar(
            select(FileChunk.data).where(FileChunk.file_id == file_id, FileChunk.seq == seq)
        )
    ) or b""


async def stream(maker: async_sessionmaker[AsyncSession], f: StoredFile) -> AsyncIterator[bytes]:
    """The file's bytes, one chunk per short database session."""
    for seq in range(f.chunk_count):
        async with maker() as session:
            yield await chunk_data(session, f.id, seq)
