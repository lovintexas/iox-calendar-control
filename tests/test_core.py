import copy
import tempfile
import unittest
from datetime import datetime, timezone, timedelta
from pathlib import Path
from calendar_core import (
    DEFAULT_CONFIG, GoogleCalendar, CalendarError, normalize_config,
    evaluate, clean_event, stamp, read_json, atomic_json,
)
from calendar_runtime import Runtime

NOW = datetime(2026,12,24,18,0,tzinfo=timezone.utc)
CAL = {"id":"calendar@group.calendar.google.com","name":"Church","timezone":"America/Chicago"}
def event(id, start, end, title="Sanctuary Occupied"):
    return clean_event({"id":id,"summary":title,"start":{"dateTime":stamp(start)},
                        "end":{"dateTime":stamp(end)}},CAL)
def config(enabled=True):
    c=copy.deepcopy(DEFAULT_CONFIG)
    c["calendar_ids"]=[CAL["id"]]
    c["rules"]=[{"id":"","name":"Sanctuary","field":"title","match":"contains","query":"sanctuary",
                 "calendar_id":"","enabled":enabled}]
    return normalize_config(c)

class Response:
    def __init__(self, body, status=200):
        self.body=body;self.status_code=status
    def json(self):return self.body
    def close(self):pass
class FakeSession:
    def __init__(self, responses):
        self.responses=list(responses);self.calls=[]
    def get(self,url,**kwargs):
        self.calls.append((url,copy.deepcopy(kwargs)))
        return self.responses.pop(0)

class CoreTests(unittest.TestCase):
    def test_overlap_and_countdown(self):
        cfg=config()
        items=[event("1",NOW-timedelta(minutes=30),NOW+timedelta(minutes=10)),
               event("2",NOW-timedelta(minutes=5),NOW+timedelta(minutes=30)),
               event("3",NOW+timedelta(minutes=60,seconds=15),NOW+timedelta(hours=2)),
               event("4",NOW+timedelta(minutes=5),NOW+timedelta(hours=1),"Choir")]
        results,count=evaluate(cfg,items,NOW)
        r=results[0]
        self.assertTrue(r["active"]);self.assertEqual(len(r["active_events"]),2)
        self.assertEqual(r["minutes"],60);self.assertEqual(count,3)
        self.assertTrue(evaluate(cfg,items,NOW+timedelta(minutes=20))[0][0]["active"])
        self.assertFalse(evaluate(cfg,items,NOW+timedelta(minutes=40))[0][0]["active"])
        self.assertEqual(evaluate(cfg,items,NOW+timedelta(minutes=65))[0][0]["minutes"],-1)
    def test_final_minute(self):
        items=[event("1",NOW+timedelta(seconds=30),NOW+timedelta(hours=1))]
        self.assertEqual(evaluate(config(),items,NOW)[0][0]["minutes"],0)
    def test_disabled_not_counted(self):
        r,count=evaluate(config(False),[event("1",NOW,NOW+timedelta(hours=1))],NOW)
        self.assertEqual(count,0);self.assertFalse(r[0]["enabled"])
    def test_all_day_exclusive_dst(self):
        e=clean_event({"id":"1","summary":"Sanctuary","start":{"date":"2026-03-08"},"end":{"date":"2026-03-09"}},CAL)
        self.assertEqual(e["start"],"2026-03-08T06:00:00+00:00")
        self.assertEqual(e["end"],"2026-03-09T05:00:00+00:00")
    def test_stable_addresses_and_retired(self):
        cfg=config();addr=cfg["rules"][0]["id"]
        updated=copy.deepcopy(cfg);updated["rules"][0]["name"]="Renamed"
        self.assertEqual(normalize_config(updated,cfg)["rules"][0]["id"],addr)
        updated["rules"]=[]
        self.assertEqual(normalize_config(updated,cfg)["retired"],[addr])
    def test_config_validation(self):
        cfg=config();bad=copy.deepcopy(cfg);bad["rules"][0]["query"]=""
        with self.assertRaises(ValueError):normalize_config(bad,cfg)
        bad=copy.deepcopy(cfg);bad["poll_seconds"]=0
        with self.assertRaises(ValueError):normalize_config(bad,cfg)
    def test_pagination_and_encoding(self):
        rawcal={"id":CAL["id"],"summary":"Church","timeZone":CAL["timezone"],"accessRole":"owner"}
        raw2={"id":"shared","summary":"Shared","accessRole":"reader","timeZone":"UTC"}
        raw={"id":"evt","summary":"Sanctuary","start":{"dateTime":stamp(NOW)},"end":{"dateTime":stamp(NOW+timedelta(hours=1))}}
        sess=FakeSession([
            Response({"kind":"calendar#calendarList","items":[rawcal],"nextPageToken":"p2"}),
            Response({"kind":"calendar#calendarList","items":[raw2]}),
            Response({"kind":"calendar#events","items":[raw],"nextPageToken":"e2"}),
            Response({"kind":"calendar#events","items":[dict(raw,id="evt2"),raw,{"status":"cancelled"}]})
        ])
        result=GoogleCalendar(lambda:"fake",sess).fetch(config(),NOW)
        self.assertEqual(len(result["calendars"]),2);self.assertEqual(len(result["events"]),2)
        self.assertEqual(result["counts"][0]["pages"],2)
        self.assertEqual(sess.calls[1][1]["params"]["pageToken"],"p2")
        self.assertEqual(sess.calls[2][1]["params"]["singleEvents"],"true")
        self.assertIn("%40",sess.calls[2][0]);self.assertEqual(sess.calls[3][1]["params"]["pageToken"],"e2")
    def test_incomplete_pagination_fails(self):
        sess=FakeSession([Response({"kind":"calendar#calendarList","items":[],"nextPageToken":"x"}),Response({},503)])
        with self.assertRaisesRegex(CalendarError,"503"):GoogleCalendar(lambda:"fake",sess).fetch(config(),NOW)
    def test_google_event_colors_and_calendar_fallback(self):
        rawcal={"id":CAL["id"],"summary":"Calendar","timeZone":CAL["timezone"],
                "accessRole":"owner","backgroundColor":"#123ABC"}
        raw={"id":"a","summary":"Event","start":{"dateTime":stamp(NOW)},"end":{"dateTime":stamp(NOW+timedelta(hours=1))}}
        sess=FakeSession([
            Response({"kind":"calendar#calendarList","items":[rawcal]}),
            Response({"kind":"calendar#events","items":[raw,dict(raw,id="b",colorId="4"),dict(raw,id="c",colorId="bad")]}),
            Response({"kind":"calendar#colors","event":{"4":{"background":"#EF1234"},"bad":{"background":"red;foo"}}})
        ])
        result=GoogleCalendar(lambda:"fake",sess).fetch(config(),NOW)
        colors={e["id"]:e["color"] for e in result["events"]}
        self.assertEqual(colors,{"a":"#123abc","b":"#ef1234","c":"#123abc"})
        self.assertEqual(sess.calls[-1][0],"https://www.googleapis.com/calendar/v3/colors")
    def test_color_failure_does_not_invalidate_events(self):
        rawcal={"id":CAL["id"],"accessRole":"owner","backgroundColor":"#123456"}
        raw={"id":"evt","colorId":"4","start":{"dateTime":stamp(NOW)},"end":{"dateTime":stamp(NOW+timedelta(hours=1))}}
        sess=FakeSession([Response({"kind":"calendar#calendarList","items":[rawcal]}),
                          Response({"kind":"calendar#events","items":[raw]}),Response({},403)])
        result=GoogleCalendar(lambda:"fake",sess).fetch(config(),NOW)
        self.assertEqual(len(result["events"]),1)
        self.assertEqual(result["events"][0]["color"],"#123456")
    def test_malformed_list_fails(self):
        with self.assertRaises(CalendarError):
            GoogleCalendar(lambda:"fake",FakeSession([Response({})])).fetch(config(),NOW)
    def test_repeated_token_fails(self):
        body={"kind":"calendar#calendarList","items":[],"nextPageToken":"x"}
        with self.assertRaisesRegex(CalendarError,"pagination"):
            GoogleCalendar(lambda:"fake",FakeSession([Response(body),Response(body)])).fetch(config(),NOW)

class FakeGoogle:
    def __init__(self):self.fail=False
    def fetch(self,cfg,on_discovery=None):
        if self.fail:raise CalendarError("test failure")
        from calendar_core import utcnow
        now=utcnow()
        return {"revision":cfg["revision"],"fetched_at":stamp(now),"window_start":stamp(now-timedelta(days=1)),
                "window_end":stamp(now+timedelta(days=1)),"calendars":[CAL],"counts":[],
                "events":[event("active",now-timedelta(minutes=1),now+timedelta(minutes=1))]}
class RuntimeTests(unittest.TestCase):
    def test_failure_and_restart_cache(self):
        with tempfile.TemporaryDirectory() as td:
            cfg=config();atomic_json(Path(td)/"calendar_config.json",cfg)
            google=FakeGoogle();rt=Runtime(td,google)
            rt.refresh();self.assertTrue(rt.valid);self.assertTrue(rt.results[0]["active"])
            google.fail=True;rt.refresh();self.assertFalse(rt.valid);self.assertEqual(len(rt.snapshot["events"]),1)
            reopened=Runtime(td,google);self.assertFalse(reopened.valid);self.assertIsNotNone(reopened.snapshot)
    def test_config_revision_rejects_stale_save(self):
        with tempfile.TemporaryDirectory() as td:
            rt=Runtime(td,FakeGoogle())
            previous=copy.deepcopy(rt.config)
            rt.save(previous)
            with self.assertRaisesRegex(ValueError,"changed"):rt.save(previous)
