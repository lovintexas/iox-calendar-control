import copy
import tempfile
import unittest
from datetime import datetime, timezone, timedelta
from pathlib import Path
from calendar_core import (
    DEFAULT_CONFIG, GoogleCalendar, CalendarError, CalendarAuthorizationError, normalize_config,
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
            Response({"kind":"calendar#events","items":[dict(raw,id="evt2"),raw,{"status":"cancelled"}]}),
            Response({"kind":"calendar#calendar"})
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
            Response({"kind":"calendar#calendar"}),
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
                          Response({"kind":"calendar#events","items":[raw]}),Response({"kind":"calendar#calendar"}),Response({},403)])
        result=GoogleCalendar(lambda:"fake",sess).fetch(config(),NOW)
        self.assertEqual(len(result["events"]),1)
        self.assertEqual(result["events"][0]["color"],"#123456")
    def test_color_rule_matches_id_not_display_color(self):
        cfg=config()
        cfg["rules"][0].update(field="color",match="exact",query="11")
        cfg=normalize_config(cfg)
        tomato=event("tomato",NOW-timedelta(minutes=3),NOW+timedelta(minutes=5))
        tomato.update(color_id="11",color="#123456") # palette unavailable
        same_rgb=event("same-rgb",NOW-timedelta(minutes=1),NOW+timedelta(minutes=10))
        same_rgb.update(color_id=None,color="#123456")
        upcoming=event("next",NOW+timedelta(minutes=45),NOW+timedelta(minutes=60))
        upcoming.update(color_id="11")
        other=event("other",NOW+timedelta(minutes=10),NOW+timedelta(minutes=20))
        other.update(color_id="4")
        results,count=evaluate(cfg,[tomato,same_rgb,upcoming,other],NOW)
        self.assertEqual(count,2)
        self.assertTrue(results[0]["active"])
        self.assertEqual(results[0]["minutes"],45)
        self.assertEqual(results[0]["next_event"]["id"],"next")
    def test_default_color_excludes_old_cache_and_explicit_colors(self):
        cfg=config()
        cfg["rules"][0].update(field="color",match="exact",query="default")
        cfg=normalize_config(cfg)
        default=event("default",NOW,NOW+timedelta(hours=1))
        explicit=event("explicit",NOW,NOW+timedelta(hours=1));explicit["color_id"]="1"
        old=dict(default,id="pre-color-cache");old.pop("color_id")
        results,count=evaluate(cfg,[default,explicit,old],NOW)
        self.assertEqual(count,1)
        self.assertEqual(results[0]["active_events"][0]["id"],"default")
        bad=copy.deepcopy(cfg);bad["rules"][0]["query"]="13"
        with self.assertRaisesRegex(ValueError,"color"):
            normalize_config(bad)
        bad=copy.deepcopy(cfg);bad["rules"][0]["match"]="contains"
        with self.assertRaisesRegex(ValueError,"color"):
            normalize_config(bad)
    def test_expanded_colors_and_legacy_compatibility(self):
        cfg=config()
        cfg["rules"][0].update(field="color",match="exact",query="4")
        for name,query in (("Cherry Blossom","rgb:#D81B60"),("Custom","rgb:#aa00ff"),
                           ("Default","default"),("Flamingo RGB","rgb:#e67c73")):
            cfg["rules"].append(dict(cfg["rules"][0],id="",name=name,query=query))
        cfg=normalize_config(cfg)
        rawcal={"id":CAL["id"],"accessRole":"owner","backgroundColor":"#d81b60"}
        raw={"id":"default","start":{"dateTime":stamp(NOW)},"end":{"dateTime":stamp(NOW+timedelta(hours=1))}}
        labels=[
            {"id":"flamingo","backgroundColor":"#e67c73"},
            {"id":"pink","backgroundColor":"#D81B60"},
            {"id":"custom","backgroundColor":"#AA00FF","name":"My custom purple"}
        ]
        sess=FakeSession([
            Response({"kind":"calendar#calendarList","items":[rawcal]}),
            Response({"kind":"calendar#events","items":[raw,
                       dict(raw,id="f",eventLabelId="flamingo",colorId="4"),
                       dict(raw,id="f2",eventLabelId="flamingo"),
                       dict(raw,id="pink",eventLabelId="pink"),
                       dict(raw,id="custom",eventLabelId="custom")]}),
            Response({"kind":"calendar#calendar","labelProperties":{"eventLabels":labels}})
        ])
        snap=GoogleCalendar(lambda:"fake",sess).fetch(cfg,NOW)
        self.assertEqual(sess.calls[1][1]["params"]["eventLabelVersion"],1)
        self.assertEqual(sess.calls[2][1]["params"]["eventLabelVersion"],1)
        self.assertEqual(len(snap["event_labels"][0]["labels"]),3)
        self.assertEqual(cfg["rules"][1]["query"],"rgb:#d81b60")
        events={e["id"]:e for e in snap["events"]}
        self.assertEqual(events["pink"]["color"],"#d81b60")
        self.assertEqual(events["custom"]["label_name"],"My custom purple")
        results, count=evaluate(cfg,snap["events"],NOW)
        self.assertEqual([r["count"] for r in results],[2,1,1,1,2])
        self.assertEqual(count,5)
        self.assertEqual(results[3]["matches"][0]["id"],"default")

    def test_color_rules_fail_closed_when_labels_unavailable(self):
        cfg=config()
        cfg["rules"][0].update(field="color",match="exact",query="rgb:#d81b60")
        cfg=normalize_config(cfg)
        rawcal={"id":CAL["id"],"accessRole":"owner"}
        raw={"id":"event","eventLabelId":"unknown","start":{"dateTime":stamp(NOW)},
             "end":{"dateTime":stamp(NOW+timedelta(hours=1))}}
        for metadata in (Response({},403),Response({"kind":"calendar#calendar"})):
            sess=FakeSession([Response({"kind":"calendar#calendarList","items":[rawcal]}),
                              Response({"kind":"calendar#events","items":[raw]}),metadata])
            with self.assertRaisesRegex(CalendarError,"previous rule state retained"):
                GoogleCalendar(lambda:"fake",sess).fetch(cfg,NOW)
        sess=FakeSession([Response({"kind":"calendar#calendarList","items":[rawcal]}),
                          Response({"kind":"calendar#events","items":[raw]}),Response({},403)])
        snapshot=GoogleCalendar(lambda:"fake",sess).fetch(config(),NOW)
        self.assertFalse(snapshot["event_labels"][0]["available"])
        self.assertIsNone(snapshot["events"][0]["assigned_color"])
        cfg["rules"][0]["query"]="default"
        self.assertEqual(evaluate(cfg,snapshot["events"],NOW)[0][0]["count"],0)

    def test_label_ids_are_calendar_scoped_and_rgb_match_cross_calendar(self):
        cfg=config()
        cfg["calendar_ids"].append("second")
        cfg["rules"][0].update(field="color",match="exact",query="rgb:#d81b60")
        cfg["rules"].append(dict(cfg["rules"][0],id="",name="Only first",calendar_id=CAL["id"]))
        cfg=normalize_config(cfg)
        raw={"id":"event","eventLabelId":"shared-label","start":{"dateTime":stamp(NOW)},
             "end":{"dateTime":stamp(NOW+timedelta(hours=1))}}
        sess=FakeSession([Response({"kind":"calendar#calendarList","items":[
            {"id":CAL["id"],"accessRole":"owner"},{"id":"second","accessRole":"reader"}]}),
            Response({"kind":"calendar#events","items":[raw]}),
            Response({"kind":"calendar#calendar","labelProperties":{"eventLabels":[
                {"id":"shared-label","backgroundColor":"#d81b60"}]}}),
            Response({"kind":"calendar#events","items":[raw,dict(raw,id="pink",eventLabelId="different-label")]}),
            Response({"kind":"calendar#calendar","labelProperties":{"eventLabels":[
                {"id":"shared-label","backgroundColor":"#aa00ff"},
                {"id":"different-label","backgroundColor":"#d81b60"}]}})
        ])
        snapshot=GoogleCalendar(lambda:"fake",sess).fetch(cfg,NOW)
        results,count=evaluate(cfg,snapshot["events"],NOW)
        self.assertEqual([r["count"] for r in results],[2,1])
        self.assertEqual(count,2)

    def test_missing_or_rejected_google_token_is_distinct_from_service_failure(self):
        with self.assertRaises(CalendarAuthorizationError):
            GoogleCalendar(lambda:None,FakeSession([])).fetch(config(),NOW)
        def missing():
            raise ValueError("no token")
        with self.assertRaises(CalendarAuthorizationError):
            GoogleCalendar(missing,FakeSession([])).fetch(config(),NOW)
        for code in (401,403,503):
            try:
                GoogleCalendar(lambda:"fake",FakeSession([Response({},code)])).fetch(config(),NOW)
            except CalendarError as exc:
                self.assertEqual(isinstance(exc,CalendarAuthorizationError),code==401)
            else:
                self.fail("HTTP failure was ignored")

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
            self.assertEqual((Path(td)/"calendar_snapshot.json").stat().st_mode & 0o777, 0o660)
            google.fail=True;rt.refresh();self.assertFalse(rt.valid);self.assertEqual(len(rt.snapshot["events"]),1)
            reopened=Runtime(td,google);self.assertFalse(reopened.valid);self.assertIsNotNone(reopened.snapshot)
    def test_authorization_notice_state_only_changes_on_auth_failure_or_success(self):
        with tempfile.TemporaryDirectory() as td:
            google=FakeGoogle()
            rt=Runtime(td,google)
            self.assertIsNone(rt.authorization_required)
            rt.refresh()
            self.assertFalse(rt.authorization_required)
            google.fail=True
            rt.refresh()
            self.assertFalse(rt.authorization_required)
            def auth_failure(*a,**k):
                raise CalendarAuthorizationError("Google HTTP 401")
            rt.google.fetch=auth_failure
            rt.refresh()
            self.assertTrue(rt.authorization_required)
            rt.google=FakeGoogle()
            rt.refresh()
            self.assertFalse(rt.authorization_required)

    def test_config_revision_rejects_stale_save(self):
        with tempfile.TemporaryDirectory() as td:
            rt=Runtime(td,FakeGoogle())
            previous=copy.deepcopy(rt.config)
            rt.save(previous)
            with self.assertRaisesRegex(ValueError,"changed"):rt.save(previous)
