"""Ingestion connector framework with sample normalizers."""
from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Iterable
from dataclasses import dataclass, field

from ..graph.models import Entity


@dataclass
class Relation:
    subject: str
    predicate: str
    object: str


@dataclass
class Normalized:
    entities: list[Entity] = field(default_factory=list)
    relations: list[Relation] = field(default_factory=list)


class Connector(ABC):
    name: str

    @abstractmethod
    def fetch(self) -> Iterable[dict]:
        """Pull raw records from the source system (stub in this release)."""

    @abstractmethod
    def normalize(self, record: dict) -> Normalized: ...

    def run(self, records: Iterable[dict] | None = None) -> Normalized:
        out = Normalized()
        for rec in records if records is not None else self.fetch():
            n = self.normalize(rec)
            out.entities += n.entities
            out.relations += n.relations
        return out


class _Stub(Connector):
    def fetch(self) -> Iterable[dict]:
        raise NotImplementedError(f"{self.name} connector requires deployment configuration")


class ERPConnector(_Stub):
    name = "erp"

    def normalize(self, r: dict) -> Normalized:
        sup = Entity(id=f"supplier:{r['vendor_id']}", type="Suppliers", name=r["vendor_name"])
        con = Entity(id=f"contract:{r['po_number']}", type="Contracts", name=f"PO {r['po_number']}",
                     properties={"value": r.get("amount")})
        return Normalized([sup, con], [Relation(con.id, "References", sup.id)])


class CRMConnector(_Stub):
    name = "crm"

    def normalize(self, r: dict) -> Normalized:
        cus = Entity(id=f"customer:{r['account_id']}", type="Customers", name=r["account_name"])
        rels = []
        ents = [cus]
        if r.get("owner"):
            p = Entity(id=f"person:{r['owner']}", type="People", name=r["owner"])
            ents.append(p)
            rels.append(Relation(p.id, "Manages", cus.id))
        return Normalized(ents, rels)


class EmailConnector(_Stub):
    name = "email"

    def normalize(self, r: dict) -> Normalized:
        doc = Entity(id=f"doc:email:{r['message_id']}", type="Documents", name=r["subject"],
                     properties={"body": r.get("body", "")})
        p = Entity(id=f"person:{r['from']}", type="People", name=r["from"])
        return Normalized([doc, p], [Relation(p.id, "Creates", doc.id)])


class ProjectMgmtConnector(_Stub):
    name = "project_management"

    def normalize(self, r: dict) -> Normalized:
        proj = Entity(id=f"project:{r['project_id']}", type="Projects", name=r["project_name"])
        ents, rels = [proj], []
        for t in r.get("tasks", []):
            task = Entity(id=f"task:{t['id']}", type="Tasks", name=t["name"])
            ents.append(task)
            rels.append(Relation(task.id, "DependsOn", proj.id))
            for dep in t.get("depends_on", []):
                rels.append(Relation(task.id, "DependsOn", f"task:{dep}"))
        return Normalized(ents, rels)


class BIMConnector(_Stub):
    """IFC property sets exported as JSON: {guid, ifc_class, name, psets: {...}}."""

    name = "bim"

    def normalize(self, r: dict) -> Normalized:
        props = {k: v for pset in r.get("psets", {}).values() for k, v in pset.items()}
        props["ifc_class"] = r["ifc_class"]
        typ = "Equipment" if "Equipment" in r["ifc_class"] or "Flow" in r["ifc_class"] else "Assets"
        return Normalized([Entity(id=f"bim:{r['guid']}", type=typ, name=r["name"], properties=props)])


class IoTConnector(_Stub):
    name = "iot"

    def normalize(self, r: dict) -> Normalized:
        eq = Entity(id=f"equipment:{r['device_id']}", type="Equipment", name=r["device_id"],
                    properties={r["metric"]: r["value"], "last_reading_at": r["timestamp"]})
        return Normalized([eq])


class DocumentConnector(_Stub):
    name = "documents"

    def normalize(self, r: dict) -> Normalized:
        return Normalized([Entity(id=f"doc:{r['path']}", type="Documents", name=r["title"],
                                  properties={"text": r.get("text", "")})])


CONNECTORS: dict[str, type[Connector]] = {
    c.name: c for c in (ERPConnector, CRMConnector, EmailConnector, ProjectMgmtConnector,
                        BIMConnector, IoTConnector, DocumentConnector)
}
