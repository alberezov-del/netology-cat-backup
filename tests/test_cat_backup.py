import json
import tempfile
import unittest
from pathlib import Path

import requests

import cat_backup


class FakeResponse:
    def __init__(self, status_code=200, payload=None):
        self.status_code = status_code
        self.payload = payload or {}
        self.content = json.dumps(self.payload).encode("utf-8")

    def json(self):
        return self.payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(response=self)


class FakeSession:
    def __init__(self):
        self.calls = []
        self.operation_responses = [
            FakeResponse(payload={"status": "in-progress"}),
            FakeResponse(payload={"status": "success"}),
        ]

    def put(self, url, **kwargs):
        self.calls.append(("put", url, kwargs))
        return FakeResponse(status_code=201)

    def post(self, url, **kwargs):
        self.calls.append(("post", url, kwargs))
        return FakeResponse(
            status_code=202,
            payload={"href": "https://cloud-api.yandex.net/v1/disk/operations/1"},
        )

    def get(self, url, **kwargs):
        self.calls.append(("get", url, kwargs))
        if "operations" in url:
            return self.operation_responses.pop(0)
        return FakeResponse(
            payload={
                "name": "hello",
                "size": 12345,
                "path": "disk:/pyapi-154/hello",
            },
        )


class CatBackupTests(unittest.TestCase):
    def test_build_cat_image_url_quotes_text(self):
        self.assertEqual(
            cat_backup.build_cat_image_url("hello cats"),
            "https://cataas.com/cat/cute/says/hello%20cats",
        )

    def test_make_disk_file_name_replaces_forbidden_characters(self):
        self.assertEqual(
            cat_backup.make_disk_file_name(" cat/name:* "),
            "cat_name__",
        )

    def test_backup_cat_pictures_uses_remote_upload_and_saves_json(self):
        session = FakeSession()
        client = cat_backup.YandexDiskClient(
            "token",
            session=session,
            poll_interval=0,
        )

        with tempfile.TemporaryDirectory() as tmp_dir:
            output_path = Path(tmp_dir) / "result.json"
            results = cat_backup.backup_cat_pictures(
                ["hello"],
                "token",
                output_path=output_path,
                client=client,
            )
            payload = json.loads(output_path.read_text(encoding="utf-8"))

        self.assertEqual(results[0].file_name, "hello")
        self.assertEqual(results[0].size, 12345)
        self.assertEqual(payload[0]["size"], 12345)

        post_calls = [call for call in session.calls if call[0] == "post"]
        self.assertEqual(len(post_calls), 1)
        upload_params = post_calls[0][2]["params"]
        self.assertEqual(upload_params["path"], "pyapi-154/hello")
        self.assertEqual(
            upload_params["url"],
            "https://cataas.com/cat/cute/says/hello",
        )
        self.assertEqual(upload_params["overwrite"], "true")

    def test_create_folder_ignores_existing_folder(self):
        class ExistingFolderSession(FakeSession):
            def put(self, url, **kwargs):
                self.calls.append(("put", url, kwargs))
                return FakeResponse(status_code=409)

        session = ExistingFolderSession()
        client = cat_backup.YandexDiskClient("token", session=session)

        client.create_folder("pyapi-154")

        self.assertEqual(session.calls[0][0], "put")


if __name__ == "__main__":
    unittest.main()
