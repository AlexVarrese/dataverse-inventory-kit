"""Regra única de escopo: o que é 'componente do cliente' neste ambiente.

Um componente entra no escopo se qualquer critério bater (motivo fica registrado):
  solution  — pertence a uma solução do escopo: listada em scope.solutions ou com publisher de prefixo do escopo
  prefix    — nome lógico começa com um prefixo de publisher (ex. contoso_)
  keyword   — palavra-chave no início de um trecho do nome (ex. 'contoso' em 'Contoso - Aprovar', 'Contoso.Plugins')
  unmanaged — componente não gerenciado (customização feita direto no ambiente)
  all       — scope.all: true

scope.exclude_prefixes descarta componentes por prefixo de nome (ex. bibliotecas de terceiros não
gerenciadas), exceto os que pertencem a uma solução do escopo. scope.exclude_microsoft (padrão: ligado) descarta
os prefixos dos publishers da Microsoft (msdyn_, mscrm_, adx_…) mesmo dentro de uma solução do escopo: incluir uma
tabela da Microsoft na solução traz junto web resources dela, que não são customização do cliente. Tabela da
Microsoft com coluna do cliente continua no escopo pelas colunas (motivo custom-columns). Cada decisão positiva é contada por
motivo × prefixo em `breakdown` — vai para o manifest e para `01 Ambiente`, para o analista ver de onde
veio o volume e ajustar o escopo.

Origem pelo publisher (scope.origem, padrão: ligado). O catálogo lê o vínculo de cada componente com TODAS as
soluções, inclusive as ocultas (isvisible = false) que a plataforma usa para instalar os apps da Microsoft. Com isso
cada componente ganha uma origem:
  cliente       — está numa solução de publisher que não é da Microsoft nem excluído, ou na camada Active
                  (customização não gerenciada), ou tem prefixo do escopo, ou é não gerenciado
  microsoft     — só aparece em soluções de publisher da Microsoft ou em soluções ocultas (fora Default/Active)
  excluido      — só aparece em soluções de publisher de scope.exclude_publishers (com ou sem soluções da Microsoft)
  indeterminada — nenhuma prova: o componente FICA no escopo (nada do cliente se perde por falta de evidência)
Web resource `cc_<controle>/…` é gerado pela plataforma para um controle PCF: herda a origem do controle (PCF do
cliente gera `cc_` também, então o prefixo sozinho não decide). Só sai do escopo o que tem prova de ser da Microsoft
ou de publisher excluído; sem catálogo (etapa desligada ou falhou), vale só a regra por nome, como antes.
"""

import re
from collections import defaultdict

_PREFIX_RE = re.compile(r"^([a-z0-9]+_)")

# Prefixos de publishers da Microsoft (apps de primeira parte: Sales, Service, Field Service, Marketing, Portais,
# USD, Finance & Operations…). Nome de web resource também começa por eles (ex. msdyn_/Scripts/x.js).
MICROSOFT_PREFIXES = ("msdyn_", "msdynce_", "msdyncrm_", "msdynmkt_", "msdynci_", "msdyusd_", "mscrm_", "msevtmgt_",
                      "msfp_", "msnfp_", "msemr_", "mserp_", "msiot_", "mspcat_", "msft_", "adx_", "mspp_", "uii_")

# Publishers da Microsoft pelo nome (uniquename ou nome de exibição), além do prefixo de personalização acima.
MICROSOFT_PUBLISHERS = (r"^microsoft", r"^dynamics ?365", r"^dynamics ?(crm|marketing)\b", r"^msdyn")

# Soluções que contêm "tudo" (Default, Basic, System…) não provam origem; Active é a camada não gerenciada.
_NEUTRAL_SOLUTIONS = {"default", "basic", "system", "activitypartysolution"}
_ACTIVE_SOLUTION = "active"

# rótulos das exclusões por origem (manifest → `01 Ambiente`)
EXCLUDED_LABELS = {"microsoft": "solução da Microsoft", "excluido": "publisher excluído",
                   "pcf-microsoft": "recurso de controle PCF da Microsoft", "pcf-excluido": "recurso de controle PCF de publisher excluído"}


def keyword_hit(keyword, name):
    """Palavra-chave no início de um trecho do nome: 'contoso' casa 'Contoso - X', 'contoso_x', 'Contoso.Plugins',
    'ContosoVendas'; não casa 'xcontoso' nem, para 'ion', 'action' (antes, 'sd' casava todo 'msdyn')."""
    return re.search(rf"(?<![a-z0-9]){re.escape(keyword)}", name) is not None


def _control_key(name):
    """'contoso_Contoso.TierPicker' / 'MscrmControls.Grid.X' → 'contoso.tierpicker' / 'mscrmcontrols.grid.x'."""
    n = (name or "").lower()
    m = _PREFIX_RE.match(n)
    return n[len(m.group(1)):] if m else n


class Scope:
    def __init__(self, cfg):
        self.cfg = cfg
        self.solution_objects = set()   # objectids dos componentes das soluções do escopo
        self.membership = {}            # objectid -> [uniquename de soluções não-sistema]
        self.tables = set()             # logical names das tabelas no escopo (preenchido pelo coletor de tabelas)
        self._seen = defaultdict(set)   # (motivo, prefixo) -> nomes únicos
        self.excluded_microsoft = defaultdict(set)  # prefixo Microsoft -> nomes descartados
        # origem pelo publisher (carregada do catálogo por load_catalog)
        self.origins_loaded = False
        self._sol_kind = {}                  # solutionid -> cliente | microsoft | excluido | ativa | neutra
        self._members = defaultdict(set)     # objectid -> {solutionid}
        self._controls = {}                  # chave do controle PCF (sem prefixo) -> objectid
        self._origin_cache = {}
        self.excluded_origin = defaultdict(set)    # motivo (EXCLUDED_LABELS) -> nomes descartados
        self.kept_undetermined = set()             # nomes mantidos sem prova de origem
        pubs = getattr(cfg, "microsoft_publishers", None)
        self._ms_pub_re = re.compile("|".join(f"(?:{p})" for p in (pubs if pubs else MICROSOFT_PUBLISHERS)), re.I)
        self._excluded_pubs = {p.strip().lower() for p in getattr(cfg, "exclude_publishers", None) or [] if p.strip()}

    # ---------------------------------------------------------------------------------------------- origem
    def _solution_kind(self, s, visible):
        uname = (s.get("uniquename") or "").lower()
        if uname == _ACTIVE_SOLUTION:
            return "ativa"
        if uname in _NEUTRAL_SOLUTIONS:
            return "neutra"
        pubs = {(s.get("publisher") or "").strip().lower(), (s.get("publisher_unique") or "").strip().lower()} - {""}
        if pubs & self._excluded_pubs:
            return "excluido"
        prefix = (s.get("publisher_prefix") or "").lower()
        if any(self._ms_pub_re.search(p) for p in pubs) or (prefix and f"{prefix}_" in MICROSOFT_PREFIXES):
            return "microsoft"
        if not visible:  # solução oculta: só a plataforma instala (apps e camadas internas da Microsoft)
            return "microsoft"
        return "cliente"

    def load_catalog(self, data):
        """Liga a origem pelo publisher a partir do catálogo (todas as soluções × componentes) e das soluções
        (visíveis e ocultas). Também completa o pertencimento às soluções visíveis e o escopo por solução."""
        cat = data.get("catalog") or {}
        if not getattr(self.cfg, "origin", True) or not cat.get("members"):
            return False
        visible = data.get("solutions") or []
        hidden = data.get("_solutions_hidden") or []
        names_by_id = {}
        for s in visible:
            sid = (s.get("id") or "").lower()
            self._sol_kind[sid] = self._solution_kind(s, True)
            names_by_id[sid] = s
        for s in hidden:
            sid = (s.get("id") or "").lower()
            if sid and sid not in self._sol_kind:
                self._sol_kind[sid] = self._solution_kind(s, False)
        extra = defaultdict(set)
        for ct, oid, sid, _beh in cat["members"]:
            oid, sid = (oid or "").lower(), (sid or "").lower()
            self._members[oid].add(sid)
            s = names_by_id.get(sid)
            if s is None or (s.get("uniquename") or "").lower() in _NEUTRAL_SOLUTIONS | {_ACTIVE_SOLUTION}:
                continue
            extra[oid].add(s["uniquename"])
            if s.get("in_scope"):  # solução do escopo (listada ou publisher com prefixo do escopo)
                self.solution_objects.add(oid)
        for oid, sols in extra.items():
            self.membership[oid] = sorted(set(self.membership.get(oid, [])) | sols, key=str.lower)
        for oid, (ct, name, _parent) in (cat.get("names") or {}).items():
            if int(ct or 0) == 66 and name:
                self._controls.setdefault(_control_key(name), oid.lower())
        self.origins_loaded = True
        self._origin_cache.clear()
        return True

    def origin(self, objectid=None, name=None, managed=None):
        """→ cliente | microsoft | excluido | pcf-microsoft | pcf-excluido | indeterminada; None sem catálogo."""
        if not self.origins_loaded:
            return None
        oid, n = (objectid or "").lower(), (name or "").lower()
        key = (oid, n, managed)
        if key not in self._origin_cache:
            self._origin_cache[key] = self._origin(oid, n, managed)
        return self._origin_cache[key]

    def _origin(self, oid, n, managed):
        kinds = {self._sol_kind.get(s, "cliente") for s in self._members.get(oid, ())} if oid else set()
        if kinds & {"cliente", "ativa"}:
            return "cliente"
        if self.cfg.prefixes and n.startswith(tuple(self.cfg.prefixes)):
            return "cliente"
        if managed is False:
            return "cliente"
        proof = kinds - {"neutra"}
        if not proof and n.startswith("cc_"):  # recurso gerado para um controle PCF: vale a origem do controle
            ctl = self._controls.get(n[3:].split("/", 1)[0])
            if ctl and ctl != oid:
                o = self._origin(ctl, "", None)
                if o in ("microsoft", "excluido"):
                    return f"pcf-{o}"
                if o == "cliente":
                    return "cliente"
        if proof and proof <= {"microsoft"}:
            return "microsoft"
        if proof and proof <= {"microsoft", "excluido"}:
            return "excluido"
        return "indeterminada"

    # ---------------------------------------------------------------------------------------------- escopo
    def reason(self, name=None, managed=None, objectid=None, keyword_match=True, by_origin=False):
        """by_origin: True descarta o que é comprovadamente da Microsoft ou de publisher excluído; "excluido" descarta
        só publisher excluído (tabelas, papéis e formulários nativos continuam: segurança e dados dependem deles)."""
        r = self._reason(name, managed, objectid, keyword_match, by_origin)
        if r and name:
            n = name.lower()
            self._seen[(r, (_PREFIX_RE.match(n) or [None, "(sem prefixo)"])[1])].add(n)
        return r

    def _reason(self, name, managed, objectid, keyword_match, by_origin=False):
        n = (name or "").lower()
        if self.is_microsoft(n):
            if self._base_reason(n, managed, objectid, keyword_match):  # conta só o que entraria sem o filtro
                self.excluded_microsoft[_PREFIX_RE.match(n).group(1)].add(n)
            return None
        r = self._base_reason(n, managed, objectid, keyword_match)
        if r and by_origin and self.origins_loaded:
            o = self.origin(objectid, name, managed)
            drop = {"excluido", "pcf-excluido"} if by_origin == "excluido" else \
                {"microsoft", "excluido", "pcf-microsoft", "pcf-excluido"}
            if o in drop:
                self.excluded_origin[EXCLUDED_LABELS[o]].add(n)
                return None
            if o == "indeterminada" and r == "all":
                self.kept_undetermined.add(n)
        return r

    def _base_reason(self, n, managed, objectid, keyword_match):
        cfg = self.cfg
        if objectid and objectid.lower() in self.solution_objects:
            return "solution"
        if cfg.exclude_prefixes and any(n.startswith(p) for p in cfg.exclude_prefixes):
            return None
        if cfg.prefixes and any(n.startswith(p) for p in cfg.prefixes):
            return "prefix"
        if keyword_match and cfg.keywords and any(keyword_hit(k, n) for k in cfg.keywords):
            return "keyword"
        if cfg.include_unmanaged and managed is False:
            return "unmanaged"
        if cfg.scope_all:
            return "all"
        return None

    def foreign_column(self, name):
        """Coluna que não é do cliente mesmo sendo "custom" para o Dataverse: app da Microsoft ou prefixo excluído."""
        n = (name or "").lower()
        return self.is_microsoft(n) or any(n.startswith(p) for p in self.cfg.exclude_prefixes or [])

    def is_microsoft(self, name):
        return bool(getattr(self.cfg, "exclude_microsoft", True)) and (name or "").lower().startswith(MICROSOFT_PREFIXES)

    def excluded_summary(self):
        return {p: len(ns) for p, ns in sorted(self.excluded_microsoft.items(), key=lambda kv: -len(kv[1]))}

    def origin_summary(self):
        """Para o manifest: exclusões por origem e o que ficou sem prova (mantido)."""
        if not self.origins_loaded:
            return {}
        out = {k: len(v) for k, v in sorted(self.excluded_origin.items(), key=lambda kv: -len(kv[1]))}
        if self.kept_undetermined:
            out["mantidos sem prova de origem"] = len(self.kept_undetermined)
        return out

    def breakdown(self):
        out = defaultdict(dict)
        for (r, p), names in self._seen.items():
            out[r][p] = len(names)
        return {r: dict(sorted(v.items(), key=lambda kv: -kv[1])) for r, v in out.items()}

    def solutions_of(self, objectid):
        return self.membership.get((objectid or "").lower(), [])
