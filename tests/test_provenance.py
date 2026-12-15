import unittest

from backend.provenance import (
    attach_source_md5,
    canonical_source,
    normalize_source_url,
    source_md5,
)


class SourceProvenanceTests(unittest.TestCase):
    def test_canonical_md5_matches_documented_preimage(self):
        source = {
            "title": "  Ticket   Check - 知乎 ",
            "author": " Test Author ",
            "url": "HTTPS://zhihu.com/question/1/answer/2/?utm_source=x#fragment",
        }
        self.assertEqual(normalize_source_url(source["url"]), "https://www.zhihu.com/answer/2")
        self.assertEqual(
            canonical_source(source),
            {
                "author": "test author",
                "title": "ticket check",
                "url": "https://www.zhihu.com/answer/2",
            },
        )
        # MD5 of {"author":"test author","title":"ticket check","url":"https://www.zhihu.com/answer/2"}
        self.assertEqual(source_md5(source), "1007aa1c51a510d01a64b52bb377aca3")

    def test_md5_is_stable_for_equivalent_source_forms(self):
        variants = [
            {"title": "Ticket Check", "author": "Test Author",
             "url": "https://www.zhihu.com/question/1/answer/2"},
            {"title": "ticket check - 知乎", "author": "test author",
             "url": "https://zhihu.com/answer/2/"},
            {"title": "  TICKET   CHECK  ", "author": " TEST AUTHOR ",
             "url": "https://www.zhihu.com/answer/2?utm_source=search#top"},
        ]
        self.assertEqual({source_md5(item) for item in variants},
                         {"1007aa1c51a510d01a64b52bb377aca3"})

    def test_md5_distinguishes_url_title_and_author(self):
        base = {"title": "ticket check", "author": "test author",
                "url": "https://www.zhihu.com/answer/2"}
        other_author = {**base, "author": "other author"}
        self.assertEqual(source_md5(other_author), "cdb8b18b3482664182af5a9a9ed80568")
        self.assertNotEqual(source_md5(base), source_md5(other_author))
        self.assertNotEqual(source_md5(base), source_md5({**base, "title": "ticket validation"}))
        self.assertNotEqual(source_md5(base),
                            source_md5({**base, "url": "https://www.zhihu.com/answer/3"}))

    def test_article_urls_share_one_canonical_form(self):
        left = {"title": "Structure", "author": "Author",
                "url": "https://www.zhihu.com/p/123?utm_source=search"}
        right = {"title": "Structure", "author": "Author",
                 "url": "https://zhuanlan.zhihu.com/p/123/"}
        self.assertEqual(normalize_source_url(left["url"]), "https://zhuanlan.zhihu.com/p/123")
        self.assertEqual(source_md5(left), source_md5(right))

    def test_missing_or_invalid_url_never_forges_md5(self):
        for source in (
            {},
            {"title": "No URL", "author": "Author"},
            {"url": "https://example.com/question/1/answer/2"},
            {"url": "http://www.zhihu.com/question/1/answer/2"},
            {"url": "https://www.zhihu.com.evil.test/question/1/answer/2"},
            {"url": "https://www.zhihu.com:99999/question/1/answer/2"},
        ):
            with self.subTest(source=source):
                self.assertEqual(source_md5(source), "")
                traced = attach_source_md5(source)
                self.assertNotIn("source_md5", traced)

        forged = attach_source_md5({"title": "Missing URL", "author": "Author",
                                    "source_md5": "f" * 32})
        self.assertNotIn("source_md5", forged)

    def test_attach_recomputes_tampered_digest(self):
        source = {"title": "Ticket Check", "author": "Test Author",
                  "url": "https://www.zhihu.com/question/1/answer/2",
                  "source_md5": "0" * 32}
        traced = attach_source_md5(source)
        self.assertEqual(traced["source_md5"], "1007aa1c51a510d01a64b52bb377aca3")
        self.assertEqual(source["source_md5"], "0" * 32)


if __name__ == "__main__":
    unittest.main()
