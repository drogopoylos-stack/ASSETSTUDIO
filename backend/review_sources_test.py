import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from asset_studio import review_sources, game_review, image_gallery


class Sources(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        for ctx in (patch.object(game_review, "_DIR", self.root / "reviews"),
                    patch.object(game_review, "settings", {})):
            ctx.start()
            self.addCleanup(ctx.stop)

    def test_only_successful_writes(self):
        log = self.root / "history.jsonl"
        def append(part):
            with log.open("a", encoding="utf8") as f:
                print(json.dumps({"message":{"content":[part]}}),file=f)
        def scan():
            return review_sources._scan(log,self.root,game_review._KINDS)
        for i,name in enumerate(["Read","Write","Edit","Write"]):
            append(dict(type="tool_use",name=name,id=str(i),input={"file_path":f"item{i}.png"}))
        self.assertEqual(scan(),{})
        for i in range(4):
            append(dict(type="tool_result",tool_use_id=str(i),is_error=i==3))
        self.assertEqual(scan(),{"item1.png":"Wrote","item2.png":"Edited"})

    def test_script_output(self):
        item = dict(type="commandExecution", status="completed", exitCode=0,
                    aggregatedOutput="Read input.png\nSaved image to: final.png")
        self.assertEqual(list(review_sources._events({"item":item},{})),[("final.png","Reported output")])
        item["exitCode"] = 1
        self.assertEqual(list(review_sources._events({"item":item},{})),[])

    def test_history(self):
        root = self.root
        path = root / "sound.wav"
        path.write_bytes(b"recording")
        backup = root / ".studio-uploads/codex"
        backup.mkdir(parents=True)
        (backup/"img.png").write_bytes(b"png")
        gallery = [{"id":"a","name":"img.png","project":str(root),"time":10},
                   {"id":"b","name":"another.png","project":str(root.parent),"time":9}]
        with patch.object(review_sources,"sources",return_value=({"sound.wav":{"river":"Wrote"}},False)), \
             patch.object(image_gallery,"gallery",return_value=gallery), \
             patch.object(image_gallery,"image_path",return_value=backup/"img.png"):
            def assets():
                return {a["file"]:a["sources"] for a in game_review.inventory(root,True)["assets"]}
            self.assertEqual(assets(),{"sound.wav":{"river":"Wrote"},".studio-uploads/codex/img.png":{"codex":"Generated"}})
            game_review.decide(root,file="sound.wav",version=game_review._version(path),provider="claude")
            self.assertEqual(assets()["sound.wav"]["claude"],"Assigned")
            path.write_bytes(b"new")
            self.assertNotIn("claude",assets()["sound.wav"])
            with self.assertRaises(ValueError):
                game_review.decide(root,file="@gallery/b/another.png",version="0",decision="approved")


if __name__ == "__main__":
    unittest.main()
