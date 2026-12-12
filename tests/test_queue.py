import io
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

import app as app_module


def fake_generated(image_paths, notes):
    return {
        "title": "Nike bluza szara M",
        "description": "Na sprzedaż bluza Nike.",
        "category": "Bluzy",
        "category_path": "Mężczyźni > Ubrania > Bluzy i swetry > Bluzy",
        "size": "M",
        "material": "Bawełna",
        "search_query": "Nike bluza hoodie",
        "brand": "Nike",
        "condition": "bardzo dobry",
        "color": "Szary",
        "hashtags": ["nike", "bluza"],
        "confidence": "high",
        "suggested_price": 85,
        "price_min": 70,
        "price_max": 100,
        "price_currency": "PLN",
        "price_reason": "test",
        "price_basis": "test",
        "price_confidence": "medium",
    }


class QueueApiTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        root = Path(self.temporary.name)
        self.saved = {name: getattr(app_module, name) for name in ("UPLOAD_DIR", "OPTIMIZED_DIR", "LISTING_DIR", "LISTING_CLEAR_FILE")}
        app_module.UPLOAD_DIR = root / "uploads"
        app_module.OPTIMIZED_DIR = root / "optimized"
        app_module.LISTING_DIR = root / "listings"
        app_module.LISTING_CLEAR_FILE = app_module.LISTING_DIR / ".cleared"
        for directory in (app_module.UPLOAD_DIR, app_module.OPTIMIZED_DIR, app_module.LISTING_DIR):
            directory.mkdir(parents=True, exist_ok=True)
        self.client = app_module.app.test_client()

    def tearDown(self):
        for name, value in self.saved.items():
            setattr(app_module, name, value)
        self.temporary.cleanup()

    def upload(self, notes="Nike M"):
        image = io.BytesIO()
        Image.new("RGB", (40, 40), "grey").save(image, "JPEG")
        image.seek(0)
        response = self.client.post(
            f"/api/upload/{app_module.SESSION_TOKEN}",
            data={"notes": notes, "photos": (image, "front.jpg")},
            content_type="multipart/form-data",
        )
        self.assertEqual(response.status_code, 200)
        return response.get_json()

    def wait_for_status(self, listing_id, status, timeout=5):
        deadline = time.time() + timeout
        while time.time() < deadline:
            listing = app_module.read_listing(listing_id)
            if listing and listing.get("status") == status:
                return listing
            time.sleep(0.05)
        self.fail(f"{listing_id} nie osiagnal statusu {status}")

    @patch.object(app_module, "generate_listing", side_effect=fake_generated)
    def test_full_queue_flow(self, _generate):
        first = self.upload()
        second = self.upload("Adidas L")
        self.assertEqual(first["status"], "generating")

        draft = self.wait_for_status(first["id"], "draft")
        self.wait_for_status(second["id"], "draft")
        self.assertEqual(draft["category_path"], ["Mężczyźni", "Ubrania", "Swetry i bluzy", "Bluzy"])
        self.assertTrue(draft["catalog_id"])
        self.assertEqual(draft["category"], "Bluzy")
        self.assertEqual(draft["condition"], "Bardzo dobry")
        self.assertEqual(draft["size"], "M")
        self.assertEqual(draft["price"], 85)

        queue = self.client.get("/api/queue").get_json()
        self.assertEqual(queue["counts"]["draft"], 2)
        self.assertEqual(len(queue["listings"]), 2)

        edited = self.client.patch(f"/api/listings/{first['id']}", json={
            "title": "Nowy tytuł", "price": "90", "category_path": "Kobiety > Ubrania > Bluzy", "status": "approved",
        }).get_json()
        self.assertEqual(edited["title"], "Nowy tytuł")
        self.assertEqual(edited["price"], 90)
        self.assertEqual(edited["category"], "Bluzy")

        approved = self.client.post("/api/queue/approve-all").get_json()
        self.assertEqual(approved["approved"], 1)

        claimed = self.client.post("/api/queue/claim").get_json()
        self.assertEqual(claimed["id"], first["id"])
        self.assertEqual(claimed["status"], "filled")
        self.assertEqual(claimed["remaining"], 1)

        self.client.patch(f"/api/listings/{first['id']}", json={"status": "published"})
        claimed_second = self.client.post("/api/queue/claim").get_json()
        self.assertEqual(claimed_second["id"], second["id"])
        self.assertEqual(self.client.post("/api/queue/claim").status_code, 404)

        counts = self.client.get("/api/queue").get_json()["counts"]
        self.assertEqual(counts["published"], 1)
        self.assertEqual(counts["filled"], 1)

    @patch.object(app_module, "generate_listing", side_effect=RuntimeError("brak AI"))
    def test_ai_error_keeps_draft_out_of_bulk_approve(self, _generate):
        listing = self.upload()
        draft = self.wait_for_status(listing["id"], "draft")
        self.assertIn("ai_error", draft)
        self.assertEqual(self.client.post("/api/queue/approve-all").get_json()["approved"], 0)

    @patch.object(app_module, "generate_listing", side_effect=fake_generated)
    def test_reject_removes_from_queue(self, _generate):
        listing = self.upload()
        self.wait_for_status(listing["id"], "draft")
        self.client.delete(f"/api/listings/{listing['id']}")
        self.assertEqual(self.client.get("/api/queue").get_json()["listings"], [])

    def test_legacy_listings_are_archived(self):
        (app_module.LISTING_DIR / "20260101000000-abcdef.json").write_text(
            json.dumps({"id": "20260101000000-abcdef", "title": "stare"}), encoding="utf-8")
        self.assertEqual(self.client.get("/api/queue").get_json()["listings"], [])


    def comparables(self):
        offers = [("Nike bluza hoodie szara", 80), ("Nike hoodie czarna M", 100), ("Nike bluza z kapturem", 90),
                  ("Adidas bluza", 300), ("Nike bluza hoodie L", 120)]
        return [{"title": title, "price": price, "url": f"https://www.vinted.pl/items/{100 + i}-x",
                 "details": [title.split()[0], "M"]} for i, (title, price) in enumerate(offers)] + [
            {"title": "zly link", "price": 1, "url": "https://evil.example/items/1"}]

    def wait_for_market(self, listing_id, timeout=5):
        deadline = time.time() + timeout
        while time.time() < deadline:
            listing = app_module.read_listing(listing_id)
            if listing.get("market_status") not in {"pricing", "waiting"}:
                return listing
            time.sleep(0.05)
        self.fail("wycena nie zakonczyla sie")

    @patch.object(app_module, "claude_available", return_value=False)
    @patch.object(app_module, "generate_listing", side_effect=fake_generated)
    def test_market_pricing_median_without_claude(self, _generate, _claude):
        listing = self.upload()
        draft = self.wait_for_status(listing["id"], "draft")
        self.assertEqual(draft["market_status"], "waiting")
        pending = self.client.get("/api/pricing/pending").get_json()["pending"]
        self.assertEqual([item["id"] for item in pending], [listing["id"]])

        result = self.client.post(f"/api/listings/{listing['id']}/comparables", json={
            "search_url": "https://www.vinted.pl/catalog?search_text=Nike", "items": self.comparables()}).get_json()
        self.assertEqual(result["count"], 5)
        priced = self.wait_for_market(listing["id"])
        self.assertEqual(priced["market_status"], "done")
        self.assertEqual(priced["market_matching_indexes"], [0, 1, 2, 4])
        self.assertEqual(priced["suggested_price"], 95)
        self.assertEqual(priced["price"], 95)
        self.assertEqual(self.client.get("/api/pricing/pending").get_json()["pending"], [])

    @patch.object(app_module, "claude_available", return_value=True)
    @patch.object(app_module, "price_with_claude", return_value={
        "matching_indexes": [0, 2], "suggested_price": 87, "price_min": 70, "price_max": 110,
        "price_reason": "Dwie pasujace oferty.", "price_confidence": "low", "price_basis": "Vinted: 2"})
    @patch.object(app_module, "generate_listing", side_effect=fake_generated)
    def test_market_pricing_with_claude_keeps_manual_price(self, _generate, _price, _claude):
        listing = self.upload()
        self.wait_for_status(listing["id"], "draft")
        self.client.patch(f"/api/listings/{listing['id']}", json={"price": "120"})
        self.client.post(f"/api/listings/{listing['id']}/comparables", json={"items": self.comparables()})
        priced = self.wait_for_market(listing["id"])
        self.assertEqual(priced["suggested_price"], 85)
        self.assertEqual(priced["price"], 120)
        self.assertEqual(priced["price_reason"], "Dwie pasujace oferty.")

        self.client.post(f"/api/listings/{listing['id']}/reprice", json={"search_query": "Nike tech fleece", "reset_manual_price": True})
        again = app_module.read_listing(listing["id"])
        self.assertEqual(again["market_status"], "waiting")
        self.assertEqual(again["search_query"], "Nike tech fleece")
        self.assertNotIn("price_manual", again)

    @patch.object(app_module, "generate_listing", side_effect=fake_generated)
    def test_no_comparables_marks_no_results(self, _generate):
        listing = self.upload()
        self.wait_for_status(listing["id"], "draft")
        result = self.client.post(f"/api/listings/{listing['id']}/comparables", json={"items": []}).get_json()
        self.assertEqual(result["market_status"], "no_results")


class ClaudeApiTest(unittest.TestCase):
    def test_call_claude_tool_request_and_parsing(self):
        class FakeResponse:
            status_code = 200

            def raise_for_status(self):
                pass

            def json(self):
                return {"stop_reason": "end_turn", "content": [{"type": "text", "text": "{\"title\": \"OK\"}"}]}

        schema = {"type": "object", "properties": {"title": {"type": "string", "maxLength": 10},
                                                     "tags": {"type": "array", "items": {"type": "string"}, "maxItems": 3, "minItems": 5}}}
        with patch.dict("os.environ", {"ANTHROPIC_API_KEY": "sk-test"}), \
                patch.object(app_module.requests, "post", return_value=FakeResponse()) as post:
            result = app_module.call_claude_tool([{"type": "text", "text": "hej"}], "narzedzie", "opis", schema)
        self.assertEqual(result, {"title": "OK"})
        kwargs = post.call_args.kwargs
        self.assertEqual(kwargs["headers"]["x-api-key"], "sk-test")
        self.assertNotIn("tool_choice", kwargs["json"])
        sent_schema = kwargs["json"]["output_config"]["format"]["schema"]
        self.assertNotIn("maxLength", sent_schema["properties"]["title"])
        self.assertNotIn("maxItems", sent_schema["properties"]["tags"])
        self.assertNotIn("minItems", sent_schema["properties"]["tags"])
        self.assertEqual(kwargs["json"]["model"], app_module.ANTHROPIC_MODEL)

    def test_missing_key_raises(self):
        with patch.dict("os.environ", {"ANTHROPIC_API_KEY": ""}):
            with self.assertRaises(RuntimeError):
                app_module.call_claude_tool([], "x", "y", {})



class BatchModeTest(QueueApiTest):
    def upload_batch(self, count=6, taken=None):
        token = app_module.SESSION_TOKEN
        batch = self.client.post(f"/api/batches/{token}", json={"notes": ""}).get_json()
        for start in range(0, count, 4):
            data = {"photos": [], "seq": [], "taken_at": []}
            for index in range(start, min(count, start + 4)):
                image = io.BytesIO()
                Image.new("RGB", (40, 40), (index * 30 % 255, 80, 80)).save(image, "JPEG")
                image.seek(0)
                data["photos"].append((image, f"zdj-{index}.jpg"))
                data["seq"].append(str(index))
                data["taken_at"].append(str(taken[index] if taken else 0))
            response = self.client.post(f"/api/batches/{token}/{batch['id']}/photos", data=data,
                                        content_type="multipart/form-data")
            self.assertEqual(response.status_code, 200)
        finish = self.client.post(f"/api/batches/{token}/{batch['id']}/finish").get_json()
        self.assertEqual(finish["photos"], count)
        return batch["id"]

    def wait_batch(self, batch_id, timeout=5):
        deadline = time.time() + timeout
        while time.time() < deadline:
            status = self.client.get(f"/api/batches/{app_module.SESSION_TOKEN}/{batch_id}").get_json()
            if status["status"] == "done":
                return status
            time.sleep(0.05)
        self.fail("partia nie zostala podzielona")

    def test_normalize_groups(self):
        groups = app_module.normalize_groups([[0, 1], [1, 3], [5]], [4], 7)
        self.assertEqual(groups, [[0, 1, 2], [3], [5, 6]])

    @patch.object(app_module, "claude_available", return_value=True)
    @patch.object(app_module, "split_with_claude", return_value=([[0, 1, 2], [4, 5]], [3]))
    @patch.object(app_module, "generate_listing", side_effect=fake_generated)
    def test_batch_split_with_claude(self, _generate, _split, _claude):
        batch_id = self.upload_batch(6)
        status = self.wait_batch(batch_id)
        self.assertEqual(status["items"], 2)
        self.assertEqual(status["split_method"], "claude")
        listings = self.client.get("/api/queue").get_json()["listings"]
        self.assertEqual([len(item["original_photos"]) for item in listings], [3, 2])
        self.assertTrue(all(item["batch_id"] == batch_id for item in listings))
        self.assertTrue(listings[0]["original_photos"][0].endswith("001-zdj-0.jpg"))

    @patch.object(app_module, "claude_available", return_value=False)
    @patch.object(app_module, "generate_listing", side_effect=fake_generated)
    def test_batch_split_by_time_without_claude(self, _generate, _claude):
        base = 1_700_000_000_000
        taken = [base, base + 5_000, base + 9_000, base + 200_000, base + 204_000, base + 400_000]
        status = self.wait_batch(self.upload_batch(6, taken))
        self.assertEqual(status["items"], 3)

    @patch.object(app_module, "claude_available", return_value=True)
    @patch.object(app_module, "split_with_claude", return_value=([[0, 1, 2], [3, 4, 5]], []))
    @patch.object(app_module, "generate_listing", side_effect=fake_generated)
    def test_move_photo_between_items(self, _generate, _split, _claude):
        self.wait_batch(self.upload_batch(6))
        first, second = self.client.get("/api/queue").get_json()["listings"]
        self.wait_for_status(first["id"], "draft")
        self.wait_for_status(second["id"], "draft")

        moved = self.client.post(f"/api/listings/{first['id']}/move-photo", json={"index": 2, "target": second["id"]})
        self.assertEqual(moved.status_code, 200)
        self.assertEqual(len(app_module.read_listing(first["id"])["photos"]), 2)
        target = app_module.read_listing(second["id"])
        self.assertEqual(len(target["photos"]), 4)
        self.assertTrue(target["needs_regeneration"])

        new = self.client.post(f"/api/listings/{first['id']}/move-photo", json={"index": 0, "target": "new"}).get_json()
        self.assertEqual(app_module.read_listing(new["target"])["batch_id"], first["batch_id"])
        self.client.post(f"/api/listings/{first['id']}/move-photo", json={"index": 0, "target": "new"})
        self.assertEqual(app_module.read_listing(first["id"])["status"], "rejected")


class PhotoEditTest(unittest.TestCase):
    setUp = QueueApiTest.setUp
    tearDown = QueueApiTest.tearDown
    upload = QueueApiTest.upload
    wait_for_status = QueueApiTest.wait_for_status

    def test_names(self):
        import photo_tools
        self.assertEqual(photo_tools.edited_name("01-a.jpeg", True, True), "01-a.jpeg__ew.jpg")
        self.assertEqual(photo_tools.edited_name("01-a.jpeg", False, False), "01-a.jpeg")
        self.assertEqual(photo_tools.original_name("01-a.jpeg__ew.jpg"), "01-a.jpeg")
        self.assertEqual(photo_tools.edit_flags("01-a.jpeg__w.jpg"), {"enhance": False, "white_bg": True})

    @patch.object(app_module, "generate_listing", side_effect=fake_generated)
    def test_enhance_white_bg_and_revert(self, _generate):
        import photo_tools

        def fake_cutout(image):
            cutout = image.convert("RGBA")
            cutout.putalpha(0)
            cutout.paste(image.crop((10, 10, 30, 30)).convert("RGBA"), (10, 10))
            return cutout

        listing = self.upload()
        self.wait_for_status(listing["id"], "draft")
        enhanced = self.client.post(f"/api/listings/{listing['id']}/photos/enhance-all", json={"enhance": True}).get_json()
        self.assertEqual(enhanced["changed"], 1)
        self.assertEqual(enhanced["photo_edits"][0]["enhance"], True)
        self.assertTrue(enhanced["original_photos"][0].endswith("__e.jpg"))

        with patch.object(photo_tools, "remove_background", side_effect=fake_cutout):
            white = self.client.post(f"/api/listings/{listing['id']}/photos/0/edit", json={"white_bg": True}).get_json()
        self.assertEqual(white["photo_edits"][0], {"enhance": True, "white_bg": True, "original": white["photo_edits"][0]["original"]})
        stored = app_module.read_listing(listing["id"])["photos"][0]
        self.assertTrue(stored.endswith("__ew.jpg"))
        self.assertTrue((app_module.UPLOAD_DIR / stored.removeprefix("/uploads/")).exists())

        reverted = self.client.post(f"/api/listings/{listing['id']}/photos/0/edit", json={"enhance": False, "white_bg": False}).get_json()
        self.assertEqual(reverted["original_photos"][0], listing["photos"][0])

    @patch.object(app_module, "generate_listing", side_effect=fake_generated)
    def test_missing_rembg_reports_instruction(self, _generate):
        import photo_tools
        listing = self.upload()
        self.wait_for_status(listing["id"], "draft")
        with patch.object(photo_tools, "remove_background", side_effect=photo_tools.BackgroundRemovalUnavailable("zainstaluj")):
            response = self.client.post(f"/api/listings/{listing['id']}/photos/0/edit", json={"white_bg": True})
        self.assertEqual(response.status_code, 501)
        self.assertEqual(response.get_json()["error"], "rembg_missing")


class SingleChunkedUploadTest(BatchModeTest):
    @patch.object(app_module, "generate_listing", side_effect=fake_generated)
    def test_single_mode_creates_one_listing(self, _generate):
        token = app_module.SESSION_TOKEN
        batch = self.client.post(f"/api/batches/{token}", json={"mode": "single", "notes": "Zara M"}).get_json()
        for start in (0, 3, 6):
            data = {"photos": [], "seq": []}
            for index in range(start, start + 3):
                image = io.BytesIO()
                Image.new("RGB", (40, 40), "grey").save(image, "JPEG")
                image.seek(0)
                data["photos"].append((image, f"z{index}.jpg"))
                data["seq"].append(str(index))
            self.client.post(f"/api/batches/{token}/{batch['id']}/photos", data=data, content_type="multipart/form-data")
        finished = self.client.post(f"/api/batches/{token}/{batch['id']}/finish").get_json()
        self.assertEqual(finished["items"], 1)
        listings = self.client.get("/api/queue").get_json()["listings"]
        self.assertEqual(len(listings), 1)
        self.assertEqual(len(listings[0]["original_photos"]), 9)
        self.assertEqual(listings[0]["notes"], "Zara M")


class ResplitTest(BatchModeTest):
    @patch.object(app_module, "claude_available", return_value=True)
    @patch.object(app_module, "generate_listing", side_effect=fake_generated)
    def test_resplit_replaces_cards(self, _generate, _claude):
        with patch.object(app_module, "split_with_claude", side_effect=RuntimeError("blad")):
            batch_id = self.upload_batch(4)
            self.assertEqual(self.wait_batch(batch_id)["split_method"], "czas")
        self.assertEqual(len(self.client.get("/api/queue").get_json()["listings"]), 1)
        with patch.object(app_module, "split_with_claude", return_value=([[0, 1], [2, 3]], [])):
            self.assertEqual(self.client.post(f"/api/batches/{batch_id}/resplit").status_code, 200)
            status = self.wait_batch(batch_id)
        self.assertEqual(status["items"], 2)
        self.assertEqual(len(self.client.get("/api/queue").get_json()["listings"]), 2)


class CatalogResolveTest(unittest.TestCase):
    def test_exact_path_kept(self):
        leaf = app_module.resolve_catalog({"category_path": ["Mężczyźni", "Ubrania", "Szorty", "Szorty cargo"]})
        self.assertEqual(leaf["id"], 1822)

    @patch.object(app_module, "claude_available", return_value=True)
    def test_claude_picks_from_shortlist(self, _claude):
        draft = {"title": "TCM spodnie trekkingowe 2w1", "category_path": ["Mężczyźni", "Ubrania", "Spodnie", "Spodnie trekkingowe"]}
        with patch.object(app_module, "call_claude_tool", return_value={"index": 1}) as call:
            leaf = app_module.resolve_catalog(draft)
        candidates = app_module.catalogs.shortlist(draft["category_path"], "TCM spodnie trekkingowe 2w1")
        self.assertEqual(leaf, candidates[1])
        self.assertIn("Dostępne kategorie", call.call_args.args[0][0]["text"])

    @patch.object(app_module, "claude_available", return_value=False)
    def test_fallback_without_claude(self, _claude):
        leaf = app_module.resolve_catalog({"category_path": ["Kobiety", "Topy sportowe"], "title": "Gymshark top"})
        self.assertEqual(leaf["path"][0], "Kobiety")


if __name__ == "__main__":
    unittest.main()
