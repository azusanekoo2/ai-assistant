"""选段预览和对话使用同一套编号规则，均需独立校验所有权和完整性。"""

import json

from tests.test_document_focus import FocusFixture
import agent
import auth
import bookmark_store
import db
import session_store


def selected(*positions):
    return {"mode": "passages", "passages": [{"doc_id": doc, "chunk_index": n} for doc, n in positions]}


class SelectedPassages(FocusFixture):
    endpoint = "/api/documents/passages/preview"

    def preview(self, ids, spec, *, code=200, headers=None, **extra):
        body = {"document_ids": ids, "document_focus": spec, **extra}
        res = self.client.post(self.endpoint, headers=self.headers if headers is None else headers, json=body)
        self.assertEqual(res.status_code, code, res.text[:200])
        self.assertEqual(res.headers["cache-control"], "no-store")
        self.assertNotIn("个人备注", res.text)
        self.assertNotIn("秘密", res.text)
        return res.json()

    def test_preview_and_turn_are_identical_without_notes_tools_vectors_or_unselected_text(self):
        self.assertTrue(self.client.get("/api/health").json()["passage_focus"])
        ids = [self.second, self.primary]
        spec = selected((self.primary, 8), (self.second, 2), (self.primary, 3))
        bookmark_store.create(self.uid, self.primary, 3, "个人备注")
        preview = self.preview(ids, spec)
        self.get_client.assert_not_called()
        self.assertFalse(db.list_sessions(self.uid))
        self.assertEqual(set(preview), {"document_scope", "sources"})
        self.assertEqual(preview["document_scope"], [
            {"id": self.second, "filename": '引号 "doc".md', "focus": {"mode": "passages", "chunk_indices": [2]}},
            {"id": self.primary, "filename": "长文.md", "focus": {"mode": "passages", "chunk_indices": [3, 8]}},
        ])
        events = self.ask(ids, spec)
        self.assertEqual(preview["sources"], events[1]["sources"])
        self.assertEqual([s["content"] for s in preview["sources"]], ["短文 2", "内容 3", "内容 8"])
        for hit in preview["sources"]:
            self.assertEqual(hit["match_mode"], "passages")
            self.assertFalse(hit["sampled"])
            self.assertNotIn("embedding", hit)
        request, = self.fake.requests
        self.assertNotIn("tools", request)
        self.assertNotIn("tool_choice", request)
        body = json.loads(request["messages"][-1]["content"])
        self.assertEqual(body["mode"], "passages")
        self.assertEqual([x["source_number"] for x in body["excerpts"]], [1, 2, 3])
        self.assertEqual([x["content"] for x in body["excerpts"]], ["短文 2", "内容 3", "内容 8"])
        for forbidden in [*ids, "个人备注", "内容 4", "秘密"]:
            self.assertNotIn(forbidden, str(request))
        sid = events[0]["session"]["id"]
        history = db.get_messages(sid, user_id=self.uid)
        self.assertEqual(history[0]["document_scope"], preview["document_scope"])
        self.assertEqual(history[1]["sources"], preview["sources"])
        self.assertFalse(db.get_messages(sid, user_id=self.other))
        self.assertNotIn("个人备注", str(history))

    def test_precise_scope_includes_positions_and_document_order_used_for_numbering(self):
        ids = [self.primary, self.second]
        spec = selected((self.primary, 1), (self.primary, 3), (self.second, 2))
        sid = self.ask(ids, spec, message="保留这条问题")[0]["session"]["id"]
        self.ask(list(reversed(ids)), spec, session_id=sid, message="顺序不同")
        self.ask(ids, selected((self.primary, 2), (self.second, 2)), session_id=sid, message="选段不同")
        self.ask(ids, {"mode": "overview"}, session_id=sid, message="概览提问")
        for request in self.fake.requests[1:]:
            self.assertEqual(len(request["messages"]), 2)
        self.ask(ids, selected((self.second, 2), (self.primary, 3), (self.primary, 1)), session_id=sid,
                 message="再次询问")
        followup = self.fake.requests[-1]["messages"]
        self.assertEqual([m["role"] for m in followup], ["system", "user", "assistant", "user"])
        self.assertEqual(followup[1]["content"], "保留这条问题")
        self.assertIn("1、3、2", followup[2]["content"])
        self.assertNotIn("不同", str(followup))
        self.assertNotIn("概览提问", str(followup))
        self.assertFalse(agent.scoped_history(db.get_messages(sid, user_id=self.uid), ids))

    def test_legacy_invalid_scope_or_parent_cannot_attach_unrelated_turn(self):
        scope = self.preview([self.primary], selected((self.primary, 3)))["document_scope"]
        prompt = {"id": 1, "role": "user", "document_scope": scope}
        reply = {"id": 7, "role": "assistant", "trace": {"parent_message_id": 1}}
        history = [
            prompt,
            {"id": 2, "role": "user", "document_scope": [{}], "trace": {"parent_message_id": 1}},
            {"id": 3, "role": "assistant", "trace": {"parent_message_id": 2}},
            {"id": 4, "role": "user", "document_scope": [{"id": []}]},
            {"id": 5, "role": "assistant", "trace": {"parent_message_id": True}},
            {"id": 6, "role": "assistant", "trace": {"parent_message_id": [1]}},
            reply,
        ]
        self.assertEqual(agent.scoped_history(history, [self.primary], selections=scope), [prompt, reply])
        self.assertEqual(agent.scoped_history(history, [self.second], selections=scope), [])

    def test_cross_account_incomplete_or_stale_scope_does_not_start_chat(self):
        valid = selected((self.primary, 2))
        self.preview([self.primary], valid, code=401, headers={})
        headers = {"Authorization": "Bearer " + auth.create_access_token(self.other, "visitor")}
        self.preview([self.primary], valid, code=404, headers=headers)
        for ids, spec, code in (
            ([self.primary], selected((self.primary, 2), (self.foreign, 1)), 404),
            ([self.primary, self.foreign], selected((self.primary, 2), (self.foreign, 1)), 404),
            ([self.primary, "unknown"], selected((self.primary, 1), ("unknown", 1)), 404),
            ([self.primary, self.primary], valid, 404),
            ([self.primary, self.second], valid, 404),
            ([self.primary, self.second], selected((self.primary, 2), (self.second, 3)), 404),
            ([self.primary], selected((self.primary, 1), (self.primary, 1)), 422),
        ):
            self.preview(ids, spec, code=code)
            self.ask(ids, spec, code=code)
        self.preview([self.primary], valid)
        db.delete_document(self.primary, self.uid)
        self.ask([self.primary], valid, code=404)
        self.get_client.assert_not_called()
        self.assertEqual(db.list_sessions(self.uid), [])

    def test_rejects_malformed_positions_overflow_or_supplied_text(self):
        ids = [self.primary]
        spec = selected((self.primary, 1))
        self.preview(ids, spec, user_id=self.other, code=422)
        self.preview(ids, {"mode": "overview"}, code=422)
        self.ask(None, spec, code=400)
        for invalid in [
            selected(), selected(*((self.primary, n) for n in range(1, 14))),
            {"mode": "passages", "passages": [1]}, dict(spec, content="个人备注"),
            {"mode": "passages", "passages": [dict(spec["passages"][0], note="个人备注")]},
            *(selected((self.primary, n)) for n in ("1", 1.5, 0, -1, True, 2**31, None)),
        ]:
            self.preview(ids, invalid, code=422)
            self.ask(ids, invalid, code=422)
        self.get_client.assert_not_called()
        self.assertEqual(db.list_sessions(self.uid), [])

    def test_all_twelve_citations_reach_history_and_opt_in_export(self):
        spec = selected(*((self.primary, n) for n in range(12, 0, -1)))
        events = self.ask([self.primary], spec)
        sources = events[1]["sources"]
        self.assertEqual([s["chunk_index"] for s in sources], list(range(1, 13)))
        sid = events[0]["session"]["id"]
        rev = session_store.details(self.uid, sid)["revision"]
        path = f"/api/sessions/{sid}/export?revision={rev}"
        txt = self.client.get(path + "&include_sources=1", headers=self.headers).text
        self.assertIn("长文.md · 片段 1、2、3、4、5、6、7、8、9、10、11、12", txt)
        raw = self.client.get(path + "&format=json", headers=self.headers).json()
        self.assertNotIn("document_scope", raw["messages"][0])
        self.assertNotIn("长文.md", str(raw))
        raw = self.client.get(path + "&format=json&include_sources=1", headers=self.headers).json()
        self.assertNotIn(self.primary, str(raw))
        self.assertEqual(raw["messages"][0]["document_scope"],
                         [{"filename": "长文.md", "chunk_indices": list(range(1, 13))}])
        self.assertEqual([s["source_number"] for s in raw["messages"][1]["sources"]], list(range(1, 13)))
        self.assertIn("选段 12 · 长文.md · 片段 12", txt)

    def test_missing_or_ambiguous_legacy_positions_never_load_a_subset(self):
        ids = [self.primary]
        with db.get_conn() as conn:
            conn.execute("DELETE FROM doc_chunks WHERE doc_id=? AND chunk_index=10", (self.primary,))
            conn.execute("""INSERT INTO doc_chunks (doc_id,chunk_index,content,embedding) VALUES (?,11,'different',X'')""",
                         (self.primary,))
        for n in (10, 11):
            spec = selected((self.primary, n), (self.primary, 17))
            self.preview(ids, spec, code=404)
            self.ask(ids, spec, code=404)
        self.get_client.assert_not_called()
        self.assertFalse(db.list_sessions(self.uid))
