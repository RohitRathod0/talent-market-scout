"""Skill canonicalisation and counting (each skill counted once per posting)."""

from __future__ import annotations

import re
from collections import Counter, defaultdict

from rapidfuzz import fuzz

from scout.schemas import PostingExtraction, SkillCount, SkillFacts, SkillPair

FUZZY_MERGE_RATIO = 92  # token_sort_ratio at which an unseen spelling joins an existing skill
TOP_N_SKILLS = 15

# canonical display name -> spellings seen in postings. Lookup ignores case, spaces, dots, hyphens.
_ALIAS_GROUPS: dict[str, list[str]] = {
    "SQL": ["sql", "structured query language", "sql queries", "sql query"],
    "PostgreSQL": ["postgres", "postgresql", "psql", "postgre sql", "postgre"],
    "MySQL": ["mysql", "my sql"],
    "Microsoft SQL Server": ["ms sql", "mssql", "sql server", "microsoft sql server", "t-sql", "tsql"],
    "Oracle Database": ["oracle", "oracle db", "oracle database", "pl/sql", "plsql"],
    "MongoDB": ["mongo", "mongodb", "mongo db"],
    "Excel": ["excel", "ms excel", "microsoft excel", "advanced excel", "excel vba", "spreadsheets"],
    "Power BI": ["powerbi", "power bi", "microsoft power bi", "ms power bi"],
    "Tableau": ["tableau", "tableau desktop"],
    "Looker": ["looker", "looker studio", "google data studio", "data studio"],
    "Python": ["python", "python programming", "py"],
    "R": ["r", "r programming", "r language"],
    "Java": ["java", "core java", "java se"],
    "JavaScript": ["js", "javascript", "java script", "ecmascript", "es6"],
    "TypeScript": ["ts", "typescript", "type script"],
    "C++": ["c++", "cpp", "c plus plus"],
    "C#": ["c#", "csharp", "c sharp"],
    ".NET": [".net", "dotnet", "dot net", ".net core", "asp.net", "aspnet"],
    "Go": ["go", "golang"],
    "React": ["react", "reactjs", "react.js", "react js"],
    "Angular": ["angular", "angularjs", "angular.js"],
    "Vue.js": ["vue", "vuejs", "vue.js"],
    "Node.js": ["node", "nodejs", "node.js", "node js"],
    "Django": ["django"],
    "Flask": ["flask"],
    "Spring Boot": ["spring boot", "springboot", "spring"],
    "HTML": ["html", "html5"],
    "CSS": ["css", "css3"],
    "AWS": ["aws", "amazon web services"],
    "GCP": ["gcp", "google cloud", "google cloud platform"],
    "Azure": ["azure", "microsoft azure", "ms azure"],
    "Kubernetes": ["k8s", "kubernetes", "kube"],
    "Docker": ["docker", "containers", "containerization", "containerisation"],
    "Terraform": ["terraform"],
    "CI/CD": ["ci/cd", "cicd", "ci cd", "continuous integration", "continuous delivery"],
    "Jenkins": ["jenkins"],
    "Git": ["git", "github", "gitlab", "version control"],
    "Linux": ["linux", "unix"],
    "Machine Learning": ["ml", "machine learning", "machine-learning"],
    "Deep Learning": ["dl", "deep learning"],
    "NLP": ["nlp", "natural language processing"],
    "Statistics": ["statistics", "statistical analysis", "stats", "statistical modelling", "statistical modeling"],
    "scikit-learn": ["sklearn", "scikit-learn", "scikit learn", "scikit"],
    "TensorFlow": ["tensorflow", "tensor flow", "tf"],
    "PyTorch": ["pytorch", "torch"],
    "Pandas": ["pandas"],
    "NumPy": ["numpy"],
    "Apache Spark": ["spark", "apache spark", "pyspark"],
    "Hadoop": ["hadoop", "hdfs"],
    "Kafka": ["kafka", "apache kafka"],
    "Airflow": ["airflow", "apache airflow"],
    "Snowflake": ["snowflake"],
    "Databricks": ["databricks"],
    "ETL": ["etl", "elt", "etl pipelines", "data pipelines"],
    "Data Visualization": ["data visualization", "data visualisation", "dataviz", "visualization", "visualisation"],
    "Data Analysis": ["data analysis", "data analytics", "analytics"],
    "Data Modeling": ["data modeling", "data modelling"],
    "SAS": ["sas"],
    "SPSS": ["spss", "ibm spss"],
    "SAP": ["sap", "sap erp", "sap s/4hana", "s/4hana"],
    "Salesforce": ["salesforce", "sfdc"],
    "Jira": ["jira", "atlassian jira"],
    "Agile": ["agile", "scrum", "agile/scrum", "kanban"],
    "REST APIs": ["rest", "rest api", "rest apis", "restful", "restful apis", "api development"],
    "Microservices": ["microservices", "micro services", "microservice architecture"],
    "AutoCAD": ["autocad", "auto cad"],
    "MATLAB": ["matlab"],
    "Google Analytics": ["google analytics", "ga4", "ga"],
    "BLS": ["bls", "basic life support"],
    "ACLS": ["acls", "advanced cardiac life support"],
    "Generative AI": ["genai", "gen ai", "generative ai", "generative artificial intelligence", "llm", "llms",
                      "large language models"],
    "AI": ["ai", "artificial intelligence", "a.i."],
}

# Words that describe a skill's packaging, not the skill: "Generative AI policy", "AI tools". They are
# stripped only when what remains is a known skill, so "data engineering" or "design systems" survive.
GENERIC_SUFFIXES = ("tools", "tool", "tooling", "platforms", "platform", "policy", "policies", "solutions",
                    "engineering", "technologies", "technology", "frameworks", "framework", "concepts",
                    "fundamentals", "skills", "development")

# Not skills a recruiter can screen for: job boards and test sites, business models, and generic
# descriptions of the job itself. Canonicalisation drops these.
NON_SKILLS = frozenset({
    "hackerrank", "leetcode", "codility", "linkedin", "indeed", "glassdoor",
    "saas", "paas", "iaas", "b2b", "b2c",
    "full stack", "full-stack", "fullstack", "full stack development", "full stack engineering",
    "software development", "software engineering", "software", "programming", "coding",
    "technology", "technologies", "platforms", "engineering", "computer science", "it",
})

_SQUASH = re.compile(r"[\s.\-_]+")
_VERSION = re.compile(r"^([a-z+#/ ]{3,}?)\s*v?\d+(\.\d+)*$")


def _squash(s: str) -> str:
    return _SQUASH.sub("", s.lower().strip())


ALIASES: dict[str, str] = {_squash(v): canon for canon, vs in _ALIAS_GROUPS.items() for v in [canon, *vs]}
_NON_SKILLS = frozenset(_squash(v) for v in NON_SKILLS)


def _strip_generic(lowered: str) -> str | None:
    """'generative ai policy' -> 'Generative AI' when the stem is a known skill, else None."""
    for suffix in GENERIC_SUFFIXES:
        if lowered.endswith(" " + suffix):
            stem = lowered[: -len(suffix) - 1].strip()
            return ALIASES.get(_squash(stem)) or _strip_generic(stem)
    return None


class SkillCanonicaliser:
    """Maps raw skill strings to canonical names. Unseen spellings fuzzy-merge into seen ones."""

    def __init__(self) -> None:
        self._seen: dict[str, str] = {}  # squashed -> canonical display
        self.variants: dict[str, set[str]] = defaultdict(set)

    def canonicalise(self, raw: str) -> str | None:
        text = re.sub(r"\s+", " ", (raw or "").strip())
        if not text or len(text) > 40:
            return None
        lowered = text.lower()
        if _squash(lowered) in _NON_SKILLS:
            return None
        canon = ALIASES.get(_squash(lowered))
        if canon is None:
            m = _VERSION.match(lowered)  # "python3" -> "python", "excel 2016" -> "excel"
            if m:
                lowered = m.group(1).strip()
                canon = ALIASES.get(_squash(lowered))
        if canon is None:
            canon = _strip_generic(lowered)
        if canon is None:
            key = _squash(lowered)
            canon = self._seen.get(key)
            if canon is None:
                spaced = lowered.replace("-", " ")
                for seen_canon in dict.fromkeys(self._seen.values()):
                    if fuzz.token_sort_ratio(spaced, seen_canon.lower().replace("-", " ")) >= FUZZY_MERGE_RATIO:
                        canon = seen_canon
                        break
            if canon is None:
                canon = text[0].upper() + text[1:] if text.islower() else text
            self._seen[key] = canon
        self.variants[canon].add(lowered)
        return canon


def canonicalise(raw: str) -> str | None:
    """Stateless canonicalisation (aliases and version stripping only)."""
    return SkillCanonicaliser().canonicalise(raw)


def count_skills(extractions: list[PostingExtraction], top_n: int = TOP_N_SKILLS) -> SkillFacts:
    """Count skills over relevant extractions, once per posting."""
    relevant = [e for e in extractions if e.is_relevant]
    canon = SkillCanonicaliser()
    counts: Counter[str] = Counter()
    samples: dict[str, list[str]] = defaultdict(list)
    per_posting_sets: list[set[str]] = []
    for e in relevant:
        per_posting = {c for s in e.skills if (c := canon.canonicalise(s))}
        per_posting_sets.append(per_posting)
        for c in per_posting:
            counts[c] += 1
            if len(samples[c]) < 5:
                samples[c].append(e.posting_id)
    n = len(relevant)
    top_pairs = skill_pairs(per_posting_sets, [s for s, _ in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:top_n]])
    top = [
        SkillCount(skill=s, count=c, share=(c / n if n else 0.0), sample_posting_ids=samples[s])
        for s, c in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:top_n]
    ]
    merged = {
        c: sorted(vs) for c, vs in canon.variants.items() if c in counts and (len(vs) > 1 or c.lower() not in vs)
    }
    return SkillFacts(n_analysed=n, top_skills=top, top_pairs=top_pairs, merged_variants=merged)


TOP_PAIRS = 5
MIN_PAIR_COUNT = 2


def skill_pairs(per_posting: list[set[str]], top: list[str]) -> list[SkillPair]:
    """Pairs of top skills requested together in the same posting, most frequent first (skill clusters)."""
    rank = {s: i for i, s in enumerate(top)}
    pairs: Counter[tuple[str, str]] = Counter()
    for skills in per_posting:
        ranked = sorted((s for s in skills if s in rank), key=rank.__getitem__)
        for i, a in enumerate(ranked):
            for b in ranked[i + 1:]:
                pairs[(a, b)] += 1
    ordered = sorted(pairs.items(), key=lambda kv: (-kv[1], rank[kv[0][0]], rank[kv[0][1]]))
    return [SkillPair(a=a, b=b, count=c) for (a, b), c in ordered[:TOP_PAIRS] if c >= MIN_PAIR_COUNT]
