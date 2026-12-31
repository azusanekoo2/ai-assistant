"""大资料库的分页、组合筛选与精确选择，不漏资料，不越过账号边界。"""

import sqlite3

from tests.semantic_fixtures import SemanticCase
import bookmark_store
import db
import document_listing
import document_store
import rag


class LibraryListingTests(SemanticCase):
    def insert(self, owner, n=112, prefix="own", when="2025"):
        with db.get_conn() as conn:
            conn.executemany(
                """INSERT INTO documents(id,user_id,filename,file_size,chunk_count,embedding_model,index_mode,created_at)
                   VALUES (?,?,?,4096,2,?,?,?)""",
                ((f"{prefix}-{i:04}", owner, f"手册 {i}_%.{('mD', 'tXT', 'Pdf')[i % 3]}",
                  "local" if i % 2 else "", "hybrid" if i % 2 else "keyword", f"{when}-{i // 8:03}")
                 for i in range(n)),
            )
            conn.executemany(
                """INSERT INTO doc_chunks(doc_id,chunk_index,content,embedding) VALUES (?,?,?,X'00')""",
                ((f"{prefix}-{i:04}", index, "甲" * 220 + f"编号 {i}_%AbC 🧭") for i in range(n) for index in (1, 2)),
            )

    def fetch(self, path="/page", *, method="post", status=200, user=None, **data):
        response = self.send(path, method, user=user, **({"json": data} if method == "post" else {}))
        self.assertEqual(response.status_code, status, response.content[:150])
        self.assertEqual(response.headers.get("cache-control"), "no-store")
        for token in ("private-note", "file_key", "source_key", "embedding_space", "other-"):
            self.assertNotIn(token, response.text)
        return response.json()

    def test_consistent_count_jobs_ties_and_legacy_read(self):
        self.insert(self.a)
        self.insert(self.b, 50, "other")
        for uid in (self.a, self.b):
            _, upload = rag._prepare_upload(uid, "pending.txt", b"pending")
            with db.get_conn() as conn:
                upload.claim(conn)
                if uid == self.a:
                    receipt = upload.upload_id
        legacy = self.fetch("", method="get")
        self.assertEqual(set(legacy), {"documents", "pending_uploads"})
        self.assertEqual(legacy["documents"], db.list_documents(self.a))
        first = self.fetch("?limit=11", method="get")
        self.assertEqual(first["total"], 113)
        self.assertEqual([row["upload_id"] for row in first["pending_uploads"]], [receipt])
        self.assertEqual(first["documents"], legacy["documents"][:11])
        self.assertEqual(set(first["next_cursor"]), {"created_at", "id"})
        rows = first["documents"].copy()
        page = first
        while page["next_cursor"]:
            page = self.fetch(cursor=page["next_cursor"], limit=11)
            self.assertLessEqual(len(page["documents"]), 11)
            self.assertNotIn("pending_uploads", page)
            rows.extend(page["documents"])
            self.assertLessEqual(len(rows), 113)
        self.assertEqual(rows, legacy["documents"])
        self.embed.assert_not_awaited()

    def test_keyset_pagination_works_when_boundary_deleted_or_earlier_rows_inserted(self):
        self.insert(self.a, 90)
        start = self.fetch()
        before = db.list_documents(self.a)
        self.assertEqual(start["documents"], before[:40])
        self.assertTrue(db.delete_document(start["next_cursor"]["id"], self.a))
        self.assertTrue(db.delete_document(before[54]["id"], self.a))
        self.insert(self.a, 3, "inserted", "9999")
        second = self.fetch(cursor=start["next_cursor"], limit=100)
        self.assertEqual(second["documents"], before[40:54] + before[55:])
        self.assertIsNone(second["next_cursor"])
        self.assertEqual(self.fetch("?limit=1", method="get")["total"], 92)
        empty = self.fetch(cursor={"created_at": "0000", "id": "' OR 1=1 --"})
        self.assertEqual(empty, {"documents": [], "next_cursor": None})

    def test_filters_combine_and_paging_excerpts_follow_original_numbers(self):
        self.insert(self.a, 102)
        self.insert(self.b, 90, "other")
        for i in (3, 9, 10, 11, 15, 21):
            bookmark_store.create(self.a, f"own-{i:04}", 1, "private-note" if i < 21 else "")
        bookmark_store.create(self.b, "other-0003", 1, "private-note")
        query = dict(file_type="md", index_mode="hybrid", saved="bookmarks", query="_%abc")
        response = self.fetch(limit=2, **query)
        self.assertEqual([d["id"] for d in response["documents"]], ["own-0021", "own-0015"])
        second = self.fetch(limit=2, cursor=response["next_cursor"], **query)
        self.assertIsNone(second["next_cursor"])
        self.assertEqual([d["id"] for d in second["documents"]], ["own-0009", "own-0003"])
        for doc in response["documents"] + second["documents"]:
            self.assertEqual(doc["chunk_index"], 1)
            self.assertLess(len(doc["excerpt"]), 120)
            self.assertIn("AbC 🧭", doc["excerpt"])
            self.assertNotIn("content", doc)
        query["saved"] = "notes"
        self.assertEqual([r["id"] for r in self.fetch(**query)["documents"]],
                         ["own-0015", "own-0009", "own-0003"])
        self.assertEqual(self.fetch(query="private-note")["documents"], [])
        self.assertEqual(len(self.fetch(file_type="pdf", index_mode="keyword")["documents"]), 17)
        self.assertEqual(len(self.fetch(file_type="txt")["documents"]), 34)
        self.embed.assert_not_awaited()

    def test_filename_search_never_reads_chunks_and_body_only_excludes_title(self):
        self.insert(self.a, 20)
        with db.get_conn() as conn:
            # SQLite 直接拒绝访问正文，确保普通页和「仅文件名」不会加载切片。
            def no_content(action, table, *_):
                return sqlite3.SQLITE_DENY if table == "doc_chunks" else sqlite3.SQLITE_OK
            conn.set_authorizer(no_content)
            self.assertEqual(len(document_listing.read(conn, self.a, limit=4)), 4)
            rows = document_listing.read(conn, self.a, query="手册 13", search_in="filename")
            self.assertEqual([row["id"] for row in rows], ["own-0013"])
            self.assertNotIn("excerpt", rows[0])
        self.assertEqual(self.fetch(query="手册 13", search_in="content")["documents"], [])
        self.assertEqual(self.fetch(query="13_%ABC", search_in="filename")["documents"], [])
        self.assertEqual(self.fetch(query="13_%ABC", search_in="content")["documents"][0]["id"], "own-0013")
        old = document_store.search_documents(self.a, "  _%abc ", limit=5, offset=6)
        new = self.fetch(query="  _%abc ", cursor=self.fetch(query="_%abc", limit=6)["next_cursor"], limit=5)
        self.assertTrue(old["has_more"])
        self.assertEqual(old["documents"], new["documents"])

    def test_resolve_only_returns_requested_owned_metadata_and_omits_absent_or_deleted(self):
        self.insert(self.a, 60)
        self.insert(self.b, 3, "other")
        ids = ["own-0000", "other-0002", self.doc_id, "missing", self.doc_id]
        rows = self.fetch("/resolve", document_ids=ids)["documents"]
        self.assertEqual({r["id"] for r in rows}, {"own-0000", self.doc_id})
        self.assertEqual(len(rows), 2)
        self.assertFalse(any("content" in row or "embedding" in row for row in rows))
        self.assertTrue(db.delete_document("own-0000", self.a))
        self.assertEqual(self.fetch("/resolve", document_ids=ids)["documents"], rows[:1])
        self.embed.assert_not_awaited()

    def test_duplicate_details_only_include_matching_rows_for_this_owner(self):
        self.insert(self.a, 55)
        self.insert(self.b, 12, "other")
        self.insert(self.a, 1, "copy")
        self.assertEqual(set(self.fetch("/duplicates", method="get")), {"groups", "skipped"})
        enriched = self.fetch("/duplicates?details=true", method="get")
        self.assertEqual(enriched["groups"], [["own-0000", "copy-0000"]])
        self.assertEqual([doc["id"] for doc in enriched["documents"]], enriched["groups"][0])
        self.assertNotIn("编号", str(enriched))
        self.assertNotIn("content", str(enriched))

    def test_invalid_inputs_and_no_auth_never_broaden_or_change_the_range(self):
        for fields in ({"user_id": self.b}, {"limit": 101}, {"limit": True}, {"cursor": {}},
                       {"cursor": {"id": "", "created_at": "now"}}, {"query": "a" * 121},
                       {"index_mode": "all"}, {"saved": "no"}, {"search_in": "notes"}, {"file_type": "docm"}):
            self.fetch(status=422, **fields)
        for ids in ([], ["a"] * 11, [""]):
            self.fetch("/resolve", status=422, document_ids=ids)
        for limit in ("0", "101", "bad"):
            self.fetch("?limit=" + limit, method="get", status=422)
        for path in ("/page", "/resolve"):
            self.assertEqual(self.client.post("/api/documents" + path, json={}).status_code, 401)
        self.embed.assert_not_awaited()
