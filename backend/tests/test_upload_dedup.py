"""Tests v72 — dedup por SHA-256 en el upload de libros (no más filas duplicadas)."""
import pytest

from core.domain.entities import Book, BookStatus
from core.use_cases.book_use_cases import DuplicateBookError, UploadBookUseCase

CONTENT_A = b"contenido del libro A" * 100


class FakeBookRepo:
    def __init__(self, existing: dict | None = None):
        self.by_hash = dict(existing or {})
        self.by_id: dict = {}
        self.saved: list = []

    def find_by_hash(self, content_hash: str) -> Book | None:
        return self.by_hash.get(content_hash)

    async def find_by_hash_async(self, content_hash: str) -> Book | None:
        return self.by_hash.get(content_hash)

    def save(self, book: Book) -> None:
        self.by_id[book.id] = book
        self.saved.append(book)

    async def save_async(self, book: Book) -> None:
        self.by_id[book.id] = book
        self.saved.append(book)


class FakeStorage:
    def __init__(self):
        self.saved = []

    def save_upload(self, content: bytes, filename: str, book_id: str) -> str:
        self.saved.append((book_id, filename))
        return f"/uploads/{book_id}/{filename}"


@pytest.mark.anyio
class TestUploadDedup:
    async def test_subida_nueva_persiste_con_hash(self):
        repo = FakeBookRepo()
        uc = UploadBookUseCase(repo, FakeStorage())
        book = await uc.execute_async(CONTENT_A, "libro.pdf")

        assert book.content_hash  # sha256 persistido en la entidad
        assert repo.saved == [book]  # se guardó exactamente una fila
        # el hash guardado corresponde al sha256 del contenido
        import hashlib
        assert book.content_hash == hashlib.sha256(CONTENT_A).hexdigest()

    async def test_subida_duplicada_lanza_error_y_no_guarda(self):
        existing = Book(
            id="abc123", filename="libro.pdf", path="/uploads/abc123/libro.pdf",
            status=BookStatus.DONE, content_hash="x",
        )
        repo = FakeBookRepo()
        import hashlib
        existing.content_hash = hashlib.sha256(CONTENT_A).hexdigest()
        repo.by_hash[existing.content_hash] = existing
        storage = FakeStorage()
        uc = UploadBookUseCase(repo, storage)

        with pytest.raises(DuplicateBookError) as exc:
            await uc.execute_async(CONTENT_A, "libro.pdf")

        assert exc.value.book.id == "abc123"
        assert repo.saved == []       # no se creó fila nueva
        assert storage.saved == []    # no se guardó el archivo de nuevo

    async def test_contenidos_distintos_no_se_dedup(self):
        repo = FakeBookRepo()
        storage = FakeStorage()
        uc = UploadBookUseCase(repo, storage)

        b1 = await uc.execute_async(CONTENT_A, "a.pdf")
        b2 = await uc.execute_async(b"otro contenido distinto", "b.pdf")

        assert b1.id != b2.id
        assert len(repo.saved) == 2