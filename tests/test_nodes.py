import sys
import types
import unittest
import copy
import logging
from calendar_core import normalize_config, DEFAULT_CONFIG

class MockNode:
    def __init__(self,poly,primary,address,name):
        self.poly=poly;self.address=address;self.name=name;self.drivers=copy.deepcopy(type(self).drivers)
    def setDriver(self,key,val,report=True,force=False):
        next(d for d in self.drivers if d["driver"]==key)["value"]=val
    def getDriver(self,key):
        return next(d["value"] for d in self.drivers if d["driver"]==key)
    def updateDrivers(self,drivers):self.drivers=copy.deepcopy(drivers)
    def reportDrivers(self):pass
mock=types.ModuleType("udi_interface");mock.Node=MockNode;mock.LOGGER=logging.getLogger("test")
sys.modules.setdefault("udi_interface",mock)
from calendar_nodes import NodePublisher

class Poly:
    def __init__(self):self.nodes={};self.removed=[]
    def addNode(self,node,**kwargs):self.nodes[node.address]=node
    def getNode(self,address):return self.nodes.get(address)
    def delNode(self,address):self.removed.append(address);self.nodes.pop(address,None)
    def renameNode(self,address,name):self.nodes[address].name=name

class NodeTests(unittest.TestCase):
    def test_node_lifecycle_holds_active_on_failure(self):
        poly=Poly();publisher=NodePublisher(poly,None)
        cfg=copy.deepcopy(DEFAULT_CONFIG);cfg["calendar_ids"]=["a"]
        cfg["rules"]=[{"name":"Sanctuary","query":"Mass","enabled":True}]
        cfg=normalize_config(cfg);addr=cfg["rules"][0]["id"]
        result=[{"id":addr,"active":True,"count":4,"minutes":60}]
        args=dict(google_connected=True,event_count=6,matched_count=4,calendar_count=1)
        status=publisher.publish(cfg,result,valid=True,**args)
        self.assertEqual(status[addr],{"ST":1,"GV1":1,"GV2":1,"GV3":4,"GV4":60})
        status=publisher.publish(cfg,[dict(result[0],active=False,minutes=-1)],valid=False,**args)
        self.assertEqual(status[addr]["ST"],1);self.assertEqual(status[addr]["GV4"],60);self.assertEqual(status[addr]["GV1"],0)
        # Echo of stale database values must not override our reported values.
        poly.nodes[addr].updateDrivers([{"driver":"ST","value":0,"uom":2}])
        self.assertEqual(poly.nodes[addr].getDriver("ST"),1)
        updated=copy.deepcopy(cfg);updated["rules"][0]["enabled"]=False
        status=publisher.publish(updated,result,valid=True,**args)
        self.assertEqual(status[addr]["ST"],0);self.assertEqual(status[addr]["GV4"],-1)
        removed=copy.deepcopy(updated);removed["rules"]=[]
        removed=normalize_config(removed,updated)
        publisher.publish(removed,[],valid=True,**args)
        self.assertIn(addr,poly.removed)
