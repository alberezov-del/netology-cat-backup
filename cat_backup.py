from __future__ import annotations

import argparse
import json
import logging
import os
import re
import sys
import time
from dataclasses import asdict, dataclass
from getpass import getpass
from pathlib import Path
from typing import Any, Iterable
from urllib.parse import quote

import requests


CATAAS_BASE_URL = "https://cataas.com"
YANDEX_RESOURCE_URL = "https://cloud-api.yandex.net/v1/disk/resources"
YANDEX_UPLOAD_URL = f"{YANDEX_RESOURCE_URL}/upload"
GROUP_NAME = "pyapi-154"
DEFAULT_RESULT_FILE = "uploaded_cats.json"
DEFAULT_TIMEOUT = 30
OPERATION_TIMEOUT = 120
POLL_INTERVAL = 2


@dataclass
class UploadResult:
    file_name: str
    size: int
    yandex_path: str
    source_url: str


class YandexDiskClient:
    def __init__(
        self,
        token: str,
        *,
        session: requests.Session | None = None,
        timeout: int = DEFAULT_TIMEOUT,
        poll_interval: float = POLL_INTERVAL,
    ) -> None:
        self.token = token.strip()
        self.session = session or requests.Session()
        self.timeout = timeout
        self.poll_interval = poll_interval

    @property
    def headers(self) -> dict[str, str]:
        if not self.token:
            raise ValueError("Yandex Disk OAuth token is empty")
        return {"Authorization": f"OAuth {self.token}"}

    def create_folder(self, folder_name: str) -> None:
        response = self.session.put(
            YANDEX_RESOURCE_URL,
            headers=self.headers,
            params={"path": folder_name},
            timeout=self.timeout,
        )
        if response.status_code == 409:
            logging.info("Папка %s уже существует", folder_name)
            return

        response.raise_for_status()
        logging.info("Папка %s создана", folder_name)

    def upload_from_url(
        self,
        source_url: str,
        disk_path: str,
        *,
        overwrite: bool = True,
    ) -> str | None:
        response = self.session.post(
            YANDEX_UPLOAD_URL,
            headers=self.headers,
            params={
                "path": disk_path,
                "url": source_url,
                "overwrite": str(overwrite).lower(),
            },
            timeout=self.timeout,
        )
        response.raise_for_status()
        logging.info("Запущена загрузка %s", disk_path)

        if not response.content:
            return None

        operation_url = response.json().get("href")
        return str(operation_url) if operation_url else None

    def wait_operation(self, operation_url: str) -> None:
        deadline = time.monotonic() + OPERATION_TIMEOUT

        while True:
            response = self.session.get(
                operation_url,
                headers=self.headers,
                timeout=self.timeout,
            )
            response.raise_for_status()
            status = response.json().get("status")

            if status == "success":
                logging.info("Операция Яндекс.Диска завершена")
                return
            if status == "failed":
                raise RuntimeError("Yandex Disk operation failed")
            if time.monotonic() >= deadline:
                raise TimeoutError("Yandex Disk operation timed out")

            time.sleep(self.poll_interval)

    def get_resource_info(self, disk_path: str) -> dict[str, Any]:
        response = self.session.get(
            YANDEX_RESOURCE_URL,
            headers=self.headers,
            params={"path": disk_path, "fields": "name,size,path"},
            timeout=self.timeout,
        )
        response.raise_for_status()
        return dict(response.json())


def build_cat_image_url(text: str) -> str:
    clean_text = text.strip()
    if not clean_text:
        raise ValueError("Image text must not be empty")
    return f"{CATAAS_BASE_URL}/cat/cute/says/{quote(clean_text, safe='')}"


def make_disk_file_name(text: str) -> str:
    clean_text = text.strip()
    if not clean_text:
        raise ValueError("File name must not be empty")

    file_name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", clean_text)
    file_name = file_name.strip(" .")
    if not file_name:
        raise ValueError("File name contains only forbidden characters")
    return file_name[:120]


def save_result_json(
    results: Iterable[UploadResult],
    output_path: str | Path,
) -> Path:
    path = Path(output_path).expanduser().resolve()
    payload = [asdict(result) for result in results]
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return path


def backup_cat_pictures(
    texts: Iterable[str],
    token: str,
    *,
    folder_name: str = GROUP_NAME,
    output_path: str | Path = DEFAULT_RESULT_FILE,
    overwrite: bool = True,
    client: YandexDiskClient | None = None,
) -> list[UploadResult]:
    client = client or YandexDiskClient(token)
    upload_results: list[UploadResult] = []

    client.create_folder(folder_name)

    for text in texts:
        file_name = make_disk_file_name(text)
        disk_path = f"{folder_name}/{file_name}"
        source_url = build_cat_image_url(text)

        logging.info("Загружаю картинку с текстом %r", text)
        operation_url = client.upload_from_url(
            source_url,
            disk_path,
            overwrite=overwrite,
        )
        if operation_url:
            client.wait_operation(operation_url)

        metadata = client.get_resource_info(disk_path)
        result = UploadResult(
            file_name=str(metadata.get("name") or file_name),
            size=int(metadata.get("size") or 0),
            yandex_path=str(metadata.get("path") or f"disk:/{disk_path}"),
            source_url=source_url,
        )
        upload_results.append(result)
        logging.info("Файл %s загружен, размер: %s байт", file_name, result.size)

    result_path = save_result_json(upload_results, output_path)
    logging.info("JSON-отчёт сохранён: %s", result_path)
    return upload_results


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Back up Cataas pictures to Yandex Disk.",
    )
    parser.add_argument(
        "-t",
        "--text",
        action="append",
        help="Текст для картинки. Можно передать несколько раз.",
    )
    parser.add_argument(
        "-g",
        "--group",
        default=os.getenv("NETOLOGY_GROUP", GROUP_NAME),
        help=f"Название папки на Яндекс.Диске. По умолчанию: {GROUP_NAME}.",
    )
    parser.add_argument(
        "-o",
        "--output",
        default=DEFAULT_RESULT_FILE,
        help=f"Путь к JSON-отчёту. По умолчанию: {DEFAULT_RESULT_FILE}.",
    )
    parser.add_argument(
        "--token",
        default=os.getenv("YANDEX_DISK_TOKEN"),
        help="OAuth-токен Яндекс.Диска. Лучше использовать переменную окружения.",
    )
    parser.add_argument(
        "--no-overwrite",
        action="store_false",
        dest="overwrite",
        help="Не перезаписывать файл, если он уже есть на Яндекс.Диске.",
    )
    return parser.parse_args(argv)


def collect_texts(values: list[str] | None) -> list[str]:
    texts = [value.strip() for value in values or [] if value.strip()]
    if not texts:
        text = input("Введите текст для картинки: ").strip()
        if text:
            texts.append(text)
    if not texts:
        raise ValueError("Нужно указать хотя бы один текст для картинки")
    return texts


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    args = parse_args(argv or sys.argv[1:])

    try:
        texts = collect_texts(args.text)
        token = args.token or getpass("Введите токен Яндекс.Диска: ").strip()
        backup_cat_pictures(
            texts,
            token,
            folder_name=args.group,
            output_path=args.output,
            overwrite=args.overwrite,
        )
    except (requests.RequestException, RuntimeError, TimeoutError, ValueError) as exc:
        logging.error("Не удалось выполнить резервное копирование: %s", exc)
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
