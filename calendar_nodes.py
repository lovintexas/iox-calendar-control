"""IoX status nodes, no unrestricted access or REST commands."""
import re
import time
import udi_interface

LOGGER = udi_interface.LOGGER

def driver(name, uom, value=0):
    return {"driver": name, "value": value, "uom": uom}

class ManagedNode(udi_interface.Node):
    """Retain our computed values when the SDK echoes older driver lists."""
    def __init__(self, *args):
        self.authoritative = {}
        super().__init__(*args)
        # Some SDK versions initialize these on subclasses rather than Node.
        self.hint = [0, 0, 0, 0]
    def updateDrivers(self, drivers):
        super().updateDrivers(drivers)
        current = {d["driver"]: d for d in self.drivers}
        for default in type(self).drivers:
            if default["driver"] not in current:
                copy = dict(default)
                self.drivers.append(copy)
                current[copy["driver"]] = copy
        for d, value in self.authoritative.items():
            if d in current:
                current[d]["value"] = value
    def report_values(self, values, force=False):
        for d, value in values.items():
            self.authoritative[d] = value
            self.setDriver(d, value, force=force)
    def query(self, command=None):
        self.reportDrivers()
    def status(self, command=None):
        self.reportDrivers()

class Controller(ManagedNode):
    id = "calendarctrl"
    drivers = [driver("ST", 25), driver("GV1", 2), driver("GV2", 56),
               driver("GV3", 56), driver("GV4", 56), driver("GV5", 56),
               driver("GV6", 2), driver("GV7", 56, -1)]
    commands = {}
    def __init__(self, poly, runtime):
        super().__init__(poly, "controller", "controller", "Google Calendar Control")
        self.runtime = runtime
    def refresh(self, command=None):
        self.runtime.request_refresh()
    commands = {"REFRESH": refresh}

class RuleNode(ManagedNode):
    id = "calendarrule"
    drivers = [driver("ST", 2), driver("GV1", 2), driver("GV2", 2),
               driver("GV3", 56), driver("GV4", 56, -1)]
    commands = {}

def safe_name(name):
    return re.sub(r"[^A-Za-z0-9 _.-]", "", name).strip()[:64] or "Calendar Rule"

class NodePublisher:
    def __init__(self, poly, runtime):
        self.poly = poly
        self.controller = Controller(poly, runtime)
        self.controller.authoritative["GV1"] = 0
        self.controller.setDriver("GV1", 0, report=False)
        self.poly.addNode(self.controller, conn_status="ST")
        self.nodes = {}
        self.deleted = set()
        self.names = {}
        self.last_force = 0
        self.last_values = {}
        self.runtime = runtime

    def publish(self, config, results, *, valid, google_connected, event_count, matched_count, calendar_count):
        if hasattr(self.poly, "isConnected") and not self.poly.isConnected():
            raise RuntimeError("Plugin MQTT disconnected")
        now = time.monotonic()
        force = now - self.last_force >= 60
        if force:
            self.last_force = now
        # Explicitly removed rules only. Never delete based on a missing calendar or bad refresh.
        for addr in config["retired"]:
            if addr not in self.deleted:
                # The SDK may know a node from its saved database even after restart.
                if addr in self.nodes or self.poly.getNode(addr):
                    self.poly.delNode(addr)
                self.nodes.pop(addr, None)
                self.last_values.pop(addr, None)
                self.names.pop(addr, None)
                self.deleted.add(addr)

        result_map = {r["id"]: r for r in results}
        active_rules = 0
        next_minutes = []
        status = {}
        for rule in config["rules"]:
            addr = rule["id"]
            result = result_map[addr]
            name = safe_name(rule["name"])
            new = addr not in self.nodes
            if new:
                node = RuleNode(self.poly, "controller", addr, name)
                # Keep last known ST/countdown from the SDK, but invalidate on startup.
                node.authoritative.update({"GV1": 0, "GV2": int(rule["enabled"])})
                node.setDriver("GV1", 0, report=False)
                node.setDriver("GV2", int(rule["enabled"]), report=False)
                self.poly.addNode(node, rename=True)
                self.nodes[addr] = node
                self.names[addr] = name
            node = self.nodes[addr]
            if self.names[addr] != name:
                self.poly.renameNode(addr, name)
                self.names[addr] = name
            enabled = rule["enabled"]
            rule_valid = valid and enabled
            values = {"GV2": int(enabled)}
            if not rule_valid:
                # Invalidate before any explicit disable; outages never create a false OFF.
                values["GV1"] = 0
                if not enabled:
                    values.update({"ST": 0, "GV3": 0, "GV4": -1})
            else:
                values.update({"ST": int(result["active"]), "GV3": result["count"],
                               "GV4": result["minutes"], "GV1": 1})
                active_rules += int(result["active"])
                if result["minutes"] >= 0:
                    next_minutes.append(result["minutes"])
            node.report_values(values, force=force or new)
            # Display the values reported, not an unverified REST readback.
            status[addr] = {key: node.authoritative.get(key, node.getDriver(key))
                            for key in ("ST", "GV1", "GV2", "GV3", "GV4")}
        ctrl = {"GV6": int(google_connected)}
        if valid:
            ctrl.update({"GV2": event_count, "GV3": matched_count, "GV4": active_rules,
                         "GV5": calendar_count, "GV7": min(next_minutes, default=-1), "GV1": 1})
        else:
            ctrl.update({"GV1": 0, "GV5": calendar_count})
        self.controller.report_values(ctrl, force=force)
        return status
