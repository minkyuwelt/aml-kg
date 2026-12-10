"""온톨로지(aml-core.ttl)와 SHACL 규칙(shapes.ttl) 읽기·검사·Neo4j 이름 변환.

적재기(2주차)는 묶음마다 rdflib 그래프를 만들어 validate()에 넣고, 위반이 없으면 Neo4j에 MERGE한다.
위반은 (노드, 경로, 메시지)로 돌아와 그대로 오류 테이블 행이 된다. 메시지 앞 [n]이 규칙 번호다.
"""

import re
from dataclasses import dataclass
from importlib.resources import files

from pyshacl import validate as _shacl
from rdflib import Graph, Namespace, URIRef
from rdflib.namespace import OWL, RDF, SH

AML = Namespace("https://aml-kg.local/ontology/core#")
KIND = Namespace("https://aml-kg.local/ontology/kind#")


def load(name: str) -> Graph:
    """패키지 안의 ttl 파일 하나를 읽는다. name은 'aml-core' 또는 'shapes'."""
    return Graph().parse(files(__package__).joinpath(f"{name}.ttl"), format="turtle")


@dataclass(frozen=True)
class Violation:
    node: str
    path: str | None
    message: str

    @property
    def rule(self) -> int | None:
        m = re.match(r"\[(\d+)\]", self.message)
        return int(m.group(1)) if m else None


def validate(data: Graph, shapes: Graph | None = None) -> list[Violation]:
    """SHACL 검사. 위반 목록을 돌려준다(비어 있으면 통과)."""
    _, report, _ = _shacl(data, shacl_graph=shapes or load("shapes"), inference="none")
    return [
        Violation(
            str(report.value(r, SH.focusNode)),
            _opt(report.value(r, SH.resultPath)),
            str(report.value(r, SH.resultMessage)),
        )
        for r in report.subjects(RDF.type, SH.ValidationResult)
    ]


def shapes_for(target: URIRef, shapes: Graph | None = None) -> Graph:
    """target 클래스의 NodeShape 하나만 뽑는다(블랭크 노드와 sh:in 같은 rdf 리스트까지 따라간다).

    거래 적재가 쓴다: 묶음에 계좌는 URI만 있고 속성이 없어 전 규칙을 돌리면 계좌 규칙이 다 걸린다.
    """
    shapes = shapes or load("shapes")
    return shapes.cbd(shapes.value(predicate=SH.targetClass, object=target))


def _opt(v) -> str | None:
    return str(v) if v is not None else None


def neo4j_name(term: URIRef, ontology: Graph) -> str:
    """ownerKind → owner_kind(속성), mayMatch → MAY_MATCH(관계), Account → Account(라벨)."""
    local = str(term).rsplit("#", 1)[-1]
    snake = re.sub(r"(?<!^)(?=[A-Z])", "_", local).lower()
    if (term, RDF.type, OWL.Class) in ontology:
        return local
    is_relation = (term, RDF.type, OWL.ObjectProperty) in ontology and not _is_concept_valued(
        term, ontology
    )
    return snake.upper() if is_relation else snake


def _is_concept_valued(term: URIRef, ontology: Graph) -> bool:
    """허용값(SKOS 개념)을 가리키는 속성은 Neo4j에서 관계가 아니라 문자열 속성이다."""
    from rdflib.namespace import RDFS, SKOS

    return (term, RDFS.range, SKOS.Concept) in ontology
