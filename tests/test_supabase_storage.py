import os
import unittest
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import patch

from app import app, project_image_url, upload_project_image


class SupabaseStorageTests(unittest.TestCase):
    def setUp(self):
        self.original_config = {
            key: app.config[key]
            for key in (
                "SUPABASE_URL",
                "SUPABASE_SERVICE_ROLE_KEY",
                "SUPABASE_STORAGE_BUCKET",
            )
        }
        app.config.update(
            SUPABASE_URL="https://example.supabase.co",
            SUPABASE_SERVICE_ROLE_KEY="test-service-key",
            SUPABASE_STORAGE_BUCKET="project-images",
        )

    def tearDown(self):
        app.config.update(self.original_config)

    @patch("app.urlopen")
    def test_uploads_image_to_supabase_storage(self, urlopen):
        image = SimpleNamespace(stream=BytesIO(b"image-bytes"))

        upload_project_image(image, "image-id.png", ".png")

        request = urlopen.call_args.args[0]
        self.assertEqual(
            request.full_url,
            "https://example.supabase.co/storage/v1/object/project-images/image-id.png",
        )
        self.assertEqual(request.get_method(), "POST")
        self.assertEqual(request.data, b"image-bytes")
        self.assertEqual(request.get_header("Content-type"), "image/png")
        self.assertEqual(
            request.get_header("Authorization"), "Bearer test-service-key"
        )

    def test_builds_public_image_url(self):
        self.assertEqual(
            project_image_url("image-id.png"),
            "https://example.supabase.co/storage/v1/object/public/"
            "project-images/image-id.png",
        )

    @patch.dict(os.environ, {"VERCEL": "1"})
    def test_refuses_local_image_storage_on_vercel(self):
        app.config["SUPABASE_URL"] = ""
        app.config["SUPABASE_SERVICE_ROLE_KEY"] = ""
        image = SimpleNamespace(stream=BytesIO(b"image-bytes"))

        with self.assertRaisesRegex(RuntimeError, "image storage is not configured"):
            upload_project_image(image, "image-id.png", ".png")


if __name__ == "__main__":
    unittest.main()
