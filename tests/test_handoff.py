import json
from pathlib import Path
import unittest

from level2.platform import assemble, context, validate


def example(name="confirmed"):
    return json.loads((Path(__file__).parents[1]/"level2/platform/examples"/(name+".json")).read_text())


def check(data):
    validate(data["ctx"], data["impact"], data["advice"], data)


class TestHandoff(unittest.TestCase):
    def test_three_cases(self):
        for name in ("confirmed", "uncertain", "false_alarm"):
            data = example(name)
            ctx = data["ctx"]
            self.assertEqual(context(ctx["report"]), ctx)
            self.assertEqual(assemble(ctx,lambda c:data["impact"],lambda c,i:data["advice"],
                                      lambda c,i,a:data),data)

    def test_reject_bad_data(self):
        for part,key,value in [
            ("impact","evidence_ids",["invented"]), ("advice","applied",True),
            ("ctx","run_id","unrelated"), ("ctx","version",2), ("advice","target",None),
            ("advice","validation","unstructured"), ("advice","evidence_ids",[])]:
            with self.subTest(key=key):
                data=example()
                data[part][key]=value
                with self.assertRaises(ValueError):
                    check(data)

    def test_read_only(self):
        for key in ("read_only_enforced","applied"):
            data=example()
            data["ctx"]["report"][key] = key=="applied"
            with self.assertRaises(ValueError):
                check(data)
        for key,value in [("applied",True), ("approval_status","approved")]:
            data=example()
            data[key]=value
            with self.assertRaises(ValueError):
                check(data)

    def test_bad_impact_stops_pipeline(self):
        with self.assertRaises(ValueError):
            assemble(example()["ctx"],lambda c:None,self.fail,self.fail)

    def test_false_alarm_no_patch(self):
        data=example("false_alarm")
        data["advice"]=example()["advice"]
        data["advice"]["evidence_ids"]=["e1"]
        with self.assertRaises(ValueError):
            check(data)

    def test_second_review(self):
        ctx=context(example()["ctx"]["report"],2,"Which field is documented?")
        self.assertEqual(ctx["version"],2)
        self.assertTrue(ctx["review_question"])
