import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

import app as app_module


class RelistApiTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        root = Path(self.temporary.name)
        self.original_paths = {
            "WARDROBE_FILE": app_module.WARDROBE_FILE,
            "RELIST_FILE": app_module.RELIST_FILE,
            "UPLOAD_DIR": app_module.UPLOAD_DIR,
            "OPTIMIZED_DIR": app_module.OPTIMIZED_DIR,
            "LISTING_DIR": app_module.LISTING_DIR,
            "LISTING_CLEAR_FILE": app_module.LISTING_CLEAR_FILE,
        }
        app_module.WARDROBE_FILE = root / "wardrobe.json"
        app_module.RELIST_FILE = root / "relist_queue.json"
        app_module.UPLOAD_DIR = root / "uploads"
        app_module.OPTIMIZED_DIR = root / "optimized"
        app_module.LISTING_DIR = root / "listings"
        app_module.LISTING_CLEAR_FILE = app_module.LISTING_DIR / ".cleared"
        for directory in (app_module.UPLOAD_DIR, app_module.OPTIMIZED_DIR, app_module.LISTING_DIR):
            directory.mkdir(parents=True, exist_ok=True)
        self.item = {
            "id": "1234567890",
            "title": "Kurtka testowa",
            "price": 80,
            "currency": "PLN",
            "url": "https://www.vinted.pl/items/1234567890-kurtka-testowa",
            "image": "https://images1.vinted.net/t/test/310x430/test.webp",
            "status": "active",
        }
        app_module.WARDROBE_FILE.write_text(
            json.dumps({"items": [self.item], "last_imported_at": None, "source_url": ""}),
            encoding="utf-8",
        )
        self.client = app_module.app.test_client()

    def tearDown(self):
        for name, value in self.original_paths.items():
            setattr(app_module, name, value)
        self.temporary.cleanup()

    def fake_download(self, job_id, _urls):
        batch = app_module.UPLOAD_DIR / f"relist-{job_id}"
        batch.mkdir(parents=True, exist_ok=True)
        path = batch / "01.jpg"
        Image.new("RGB", (120, 160), "white").save(path, "JPEG")
        return [f"/uploads/relist-{job_id}/01.jpg"]

    def test_complete_relist_flow(self):
        key = app_module.item_key(self.item)
        queued = self.client.post("/api/relist/queue", json={"keys": [key]})
        self.assertEqual(queued.status_code, 200)
        self.assertEqual(queued.get_json()["created"], 1)

        next_job = self.client.get("/api/relist/next")
        self.assertEqual(next_job.status_code, 200)
        job_id = next_job.get_json()["id"]

        capture_payload = {
            "url": "https://www.vinted.pl/items/1234567890",
            "title": "Kurtka testowa",
            "description": "Pelny opis starego ogloszenia.",
            "price": 80,
            "currency": "PLN",
            "brand": "Nike",
            "size": "M",
            "condition": "Bardzo dobry",
            "category_path": ["Książki i multimedia", "Książki", "Podręczniki i materiały do nauki"],
            "details": {
                "language_book": "Polski",
                "author": "Marcin Kurczab",
                "book_title": "Matematyka LO 1 Zbiór zadań",
                "isbn_nav": "9788375941807",
            },
            "photos": ["https://images1.vinted.net/t/test/800x1000/test.webp"],
        }
        with patch.object(app_module, "download_relist_photos", side_effect=self.fake_download):
            captured = self.client.post(f"/api/relist/capture/{job_id}", json=capture_payload)
        self.assertEqual(captured.status_code, 200)
        self.assertEqual(captured.get_json()["job"]["status"], "prepared")
        self.assertEqual(len(captured.get_json()["listing"]["photos"]), 1)
        self.assertEqual(captured.get_json()["listing"]["category"], "Podręczniki i materiały do nauki")
        self.assertEqual(captured.get_json()["listing"]["language"], "Polski")
        self.assertEqual(captured.get_json()["listing"]["author"], "Marcin Kurczab")
        self.assertEqual(captured.get_json()["listing"]["isbn"], "9788375941807")

        old_url = self.client.post(f"/api/relist/job/{job_id}/published", json={"new_url": self.item["url"]})
        self.assertEqual(old_url.status_code, 400)

        published = self.client.post(
            f"/api/relist/job/{job_id}/published",
            json={"new_url": "https://www.vinted.pl/items/9999999999-nowa-kurtka"},
        )
        self.assertEqual(published.status_code, 200)
        self.assertEqual(published.get_json()["job"]["status"], "published")

        deleted = self.client.post(f"/api/relist/job/{job_id}/source-deleted")
        self.assertEqual(deleted.status_code, 200)
        self.assertEqual(deleted.get_json()["job"]["status"], "deleted")
        self.assertEqual(app_module.load_wardrobe()["items"], [])

    def test_rejects_non_vinted_image_host(self):
        self.assertTrue(app_module.valid_vinted_image_url("https://images1.vinted.net/t/a.jpg"))
        self.assertFalse(app_module.valid_vinted_image_url("https://example.com/a.jpg"))
        self.assertFalse(app_module.valid_vinted_image_url("file:///C:/secret.jpg"))

    def test_recognizes_same_item_with_or_without_slug(self):
        short_url = "https://www.vinted.pl/items/1234567890"
        slug_url = "https://www.vinted.pl/items/1234567890-kurtka-testowa"
        other_url = "https://www.vinted.pl/items/9999999999-inny-przedmiot"
        self.assertTrue(app_module.same_vinted_item(short_url, slug_url))
        self.assertFalse(app_module.same_vinted_item(short_url, other_url))
        self.assertFalse(app_module.same_vinted_item(short_url, "https://example.com/items/1234567890"))


if __name__ == "__main__":
    unittest.main()
