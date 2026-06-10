"""A minimal item pipeline that streams each scraped item to a JSON-Lines file.

Used instead of Scrapy's built-in ``FEEDS`` exporter because that buffers and only flushes on
close -- which would make a running crawl's ``crawl_results`` return nothing until it finished.
This pipeline flushes after every item, so progress is visible in real time.
"""

from __future__ import annotations

import json


class JsonLinesWriterPipeline:
    OUTPUT_SETTING = "SCRAPY_MCP_OUTPUT"

    @classmethod
    def from_crawler(cls, crawler):
        return cls(crawler.settings.get(cls.OUTPUT_SETTING))

    def __init__(self, path: str):
        self.path = path
        self._file = None

    def open_spider(self, spider):
        # Truncate/create up front so the file always exists, even for a zero-item crawl.
        self._file = open(self.path, "w", encoding="utf-8")

    def close_spider(self, spider):
        if self._file is not None:
            self._file.close()
            self._file = None

    def process_item(self, item, spider):
        self._file.write(json.dumps(dict(item), ensure_ascii=False) + "\n")
        self._file.flush()
        return item
