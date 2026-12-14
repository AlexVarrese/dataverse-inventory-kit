"""Federação: vários vaults (unidades de negócio, ambientes) lidos juntos, sem nova extração.

Cada vault continua sendo o produto da sua unidade; a federação só lê `Componentes.csv`, `Dependências.csv`,
as notas de `Soluções/` e o `AGENT-INDEX.md` de cada pasta de ambiente e responde à pergunta que um vault sozinho
não responde: "isto, ou algo com o mesmo nome, existe em outra unidade, e onde?".

    dvinv onde-existe contoso_/js/form.js --vault UnidadeA=a/Dataverse/PRD --vault UnidadeB=b/Dataverse/PRD
    dvinv federar --vault a --vault b --saida Federação

`federar` grava, na pasta de saída: `00 Federação.md`, `Componentes federados.csv` (mesma chave em mais de uma
unidade), `Coincidências de nome.csv` (mesmo tipo e nome com chaves diferentes) e `Soluções federadas.csv`.

Os nós vêm dos dois CSVs de cada vault (como em `consulta.py`), então ponta de dependência que não está em
`Componentes.csv` também entra. Presença com a mesma chave indica origem provável comum, não reúso aprovado; nome
igual é indício a revisar; ausência num vault não prova ausência na unidade (escopo e data de cada extração).
"""

import csv
import io
import re
from collections import Counter, defaultdict
from pathlib import Path

from .consulta import Inventario, cmd_buscar

RUN_ID_RE = re.compile(r"^(\d{4})(\d{2})(\d{2})T")
FILES = ("00 Federação.md", "Componentes federados.csv", "Coincidências de nome.csv", "Soluções federadas.csv")
NOTE_TABLE_MAX = 50


def _frontmatter(path):
    import yaml
    text = path.read_text(encoding="utf-8", errors="replace")
    if text.startswith("---\n"):
        end = text.find("\n---\n", 4)
        if end > 0:
            try:
                return yaml.safe_load(text[4:end]) or {}
            except yaml.YAMLError:
                return {}
    return {}


class Fonte:
    """Uma pasta de ambiente de um vault (ex. unidadeA/Dataverse/PRD), com rótulo."""

    def __init__(self, label, env_dir):
        self.label, self.dir = label, Path(env_dir)
        self.inv = Inventario(self.dir)
        idx = self.dir / "AGENT-INDEX.md"
        self.snapshot = str(_frontmatter(idx).get("snapshot") or "") if idx.exists() else ""
        m = RUN_ID_RE.match(self.snapshot)
        self.extracao = f"{m[1]}-{m[2]}-{m[3]}" if m else "?"
        self.solucoes = {}
        for p in sorted((self.dir / "Soluções").glob("*.md")):
            fm = _frontmatter(p)
            if fm.get("tipo") == "solucao" and fm.get("nome"):
                self.solucoes[str(fm["nome"])] = fm

    def escopo(self):
        return [c for c in self.inv.comp.values() if c["escopo"]]


def _default_label(env_dir):
    p = Path(env_dir).resolve()
    return f"{p.parent.parent.name}/{p.name}" if p.parent.name == "Dataverse" else p.name


def fontes(specs):
    """`ROTULO=pasta` ou `pasta`. A pasta é a do ambiente (tem Dependências.csv) ou a raiz de um vault — nesse
    caso entra cada `Dataverse/<AMB>` dela."""
    out = []
    for spec in specs:
        label, sep, path = spec.partition("=")
        if not sep:
            label, path = "", spec
        root = Path(path)
        if (root / "Dependências.csv").exists():
            dirs = [root]
        else:
            dirs = sorted(p.parent for p in root.glob("Dataverse/*/Dependências.csv"))
            if not dirs:
                raise SystemExit(f"{root}: nem pasta de ambiente (Dependências.csv) nem raiz de vault com "
                                 "Dataverse/<AMB>/ — gere o vault com o dvinv 0.6+")
        for d in dirs:
            lb = (f"{label}/{d.name}" if len(dirs) > 1 else label) if label else _default_label(d)
            out.append((lb, d))
    labels = Counter(lb for lb, _ in out)
    dup = [lb for lb, n in labels.items() if n > 1]
    if dup:
        raise SystemExit(f"rótulo repetido: {', '.join(dup)} — use ROTULO=pasta em --vault")
    # a mesma pasta com dois rótulos (ou por um atalho/caminho relativo) contaria cada componente como presente em
    # duas unidades — reúso que não existe
    por_pasta = {}
    for lb, d in out:
        por_pasta.setdefault(Path(d).resolve(), []).append(lb)
    rep = [f"{', '.join(lbs)} ({p})" for p, lbs in por_pasta.items() if len(lbs) > 1]
    if rep:
        raise SystemExit(f"o mesmo vault entrou mais de uma vez: {'; '.join(rep)} — cada --vault deve ser uma "
                         "unidade diferente")
    if not out:
        raise SystemExit("informe ao menos um --vault")
    return [Fonte(lb, d) for lb, d in out]


# ---------- onde-existe ----------
def cmd_onde_existe(fs, termo, limit=30):
    hits = {f.label: f.inv.find(termo, limit) for f in fs}
    com = [f.label for f in fs if hits[f.label]]
    sem = [f.label for f in fs if not hits[f.label]]
    out = [f"# Onde existe — '{termo}' em {len(fs)} unidade(s)",
           f"com resultado: {', '.join(com) or '—'} · sem resultado: {', '.join(sem) or '—'}",
           "(busca por chave, GUID ou nome, como `buscar`; nome igual é indício, não equivalência)"]
    for f in fs:
        out += ["", f"## {f.label} (extração {f.extracao})"]
        out.append(cmd_buscar(f.inv, termo, limit) if hits[f.label] else "nada encontrado")
    return "\n".join(out)


# ---------- federar ----------
def _guid_status(ids):
    vals = set(ids)
    if len(ids) < 2:
        return ""
    if "" in vals:
        return "?"
    return "sim" if len(vals) == 1 else "não"


def federate(fs, todos=False):
    """→ dict com as linhas dos três CSVs e os números da nota."""
    by_key = defaultdict(dict)                     # chave -> {rótulo: comp}
    by_name = defaultdict(lambda: defaultdict(set))  # (tipo, nome) -> {rótulo: {chaves}}
    for f in fs:
        for c in (f.inv.comp.values() if todos else f.escopo()):
            by_key[c["chave"]][f.label] = c
            nome = (c["nome"] or "").strip()
            if nome and nome.lower() != c["chave"].lower():
                by_name[((c["tipo"] or "").lower(), nome.lower())][f.label].add(c["chave"])
    order = [f.label for f in fs]

    comp_rows = []
    for chave, per in by_key.items():
        if len(per) < 2:
            continue
        labels = [lb for lb in order if lb in per]
        any_c = per[labels[0]]
        comp_rows.append([
            chave, any_c["tipo"] or "", next((per[lb]["nome"] for lb in labels if per[lb]["nome"]), ""), len(labels),
            "; ".join(labels), _guid_status([per[lb]["id"] or "" for lb in labels]),
            " | ".join(f"{lb}: {per[lb]['solucoes']}" for lb in labels if per[lb]["solucoes"]),
            " | ".join(f"{lb}: {per[lb]['nota']}" for lb in labels if per[lb]["nota"])])
    comp_rows.sort(key=lambda r: (-r[3], r[1], r[2].lower(), r[0]))

    name_rows = []
    for (tipo, _nome), per in by_name.items():
        keys = set().union(*per.values())
        if len(per) < 2 or len(keys) < 2:
            continue
        labels = [lb for lb in order if lb in per]
        nome = next(by_key[k][lb]["nome"] for lb in labels for k in sorted(per[lb]))
        tipo_ = next(by_key[k][lb]["tipo"] for lb in labels for k in sorted(per[lb]))
        name_rows.append([tipo_ or tipo, nome, len(labels),
                          " | ".join(f"{lb}: {', '.join(sorted(per[lb]))}" for lb in labels)])
    name_rows.sort(key=lambda r: (-r[2], r[0], r[1].lower()))

    sol_rows = []
    for nome in sorted({n for f in fs for n in f.solucoes}, key=str.lower):
        per = [(f.label, f.solucoes[nome]) for f in fs if nome in f.solucoes]
        vers = {str(fm.get("versao") or "") for _, fm in per}
        sol_rows.append([nome, len(per), "; ".join(lb for lb, _ in per),
                         " | ".join(f"{lb}: {fm.get('versao') or '?'} "
                                    f"({'gerenciada' if fm.get('gerenciada') else 'não gerenciada'})" for lb, fm in per),
                         "sim" if len(per) > 1 and len(vers) > 1 else "",
                         next((str(fm.get("publisher")) for _, fm in per if fm.get("publisher")), "")])
    sol_rows.sort(key=lambda r: (-r[1], r[0].lower()))
    return {"componentes": comp_rows, "nomes": name_rows, "solucoes": sol_rows, "chaves": by_key, "todos": todos}


def _csv(path, header, rows):
    buf = io.StringIO()
    csv.writer(buf, delimiter=";", lineterminator="\n").writerows([header] + rows)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write("\ufeff" + buf.getvalue())


def _md(headers, rows):
    if not rows:
        return "_nenhum_\n"
    esc = lambda x: str(x if x is not None else "").replace("|", "\\|").replace("\n", " ")  # noqa: E731
    return "\n".join(["| " + " | ".join(headers) + " |", "|" + "---|" * len(headers)]
                     + ["| " + " | ".join(esc(c) for c in r) + " |" for r in rows]) + "\n"


def write(fs, saida, todos=False):
    """Grava os quatro arquivos da federação em `saida` (só eles; o resto da pasta fica como está)."""
    saida = Path(saida)
    saida.mkdir(parents=True, exist_ok=True)
    r = federate(fs, todos)
    _csv(saida / "Componentes federados.csv",
         ["Chave", "Tipo", "Nome", "Unidades", "Presente em", "Mesmo GUID", "Soluções", "Notas"], r["componentes"])
    _csv(saida / "Coincidências de nome.csv", ["Tipo", "Nome", "Unidades", "Chaves por unidade"], r["nomes"])
    _csv(saida / "Soluções federadas.csv",
         ["Solução", "Unidades", "Presente em", "Versão por unidade", "Versões diferentes", "Publisher"], r["solucoes"])

    escopo = {f.label: {c["chave"] for c in f.escopo()} for f in fs}
    shared = {row[0] for row in r["componentes"]}
    tipos = Counter(row[1] or "?" for row in r["componentes"])
    sol_shared = [row for row in r["solucoes"] if row[1] > 1]
    b = ["# Federação de inventários", "",
         f"{len(fs)} pasta(s) de ambiente lidas juntas · componentes {'de todo o catálogo' if todos else 'do escopo'} "
         "de cada vault · gerado por `dvinv federar` (não editar: é regravado).", "",
         "> [!warning] Como ler",
         "> - **Mesma chave em duas unidades** indica origem provável comum (mesma solução ou cópia), não reúso aprovado.",
         "> - **Nome igual com chave diferente** (`Coincidências de nome.csv`) é indício de implementação paralela, "
         "a revisar: só a comparação de finalidade, contrato, dados e dependências, com o owner, prova equivalência.",
         "> - **Ausência** num vault não prova ausência na unidade: cada vault tem o seu escopo e a sua data de extração.", "",
         "## Fontes", "",
         _md(["Unidade", "Pasta", "Extração", "Componentes no escopo", "Exclusivos", "Soluções com nota"],
             [[f.label, f.dir.as_posix(), f.extracao, len(escopo[f.label]), len(escopo[f.label] - shared),
               len(f.solucoes)] for f in fs]),
         "## Resumo", "",
         f"- **{len(r['componentes'])}** componente(s) com a mesma chave em mais de uma unidade "
         f"(mesmo GUID em {sum(1 for x in r['componentes'] if x[5] == 'sim')}) — `Componentes federados.csv`.",
         f"- **{len(r['nomes'])}** coincidência(s) de nome com chaves diferentes — `Coincidências de nome.csv`.",
         f"- **{len(sol_shared)}** solução(ões) em mais de uma unidade, "
         f"{sum(1 for x in sol_shared if x[4] == 'sim')} com versões diferentes — `Soluções federadas.csv`.", "",
         "## Componentes em mais de uma unidade, por tipo", "",
         _md(["Tipo", "Componentes"], tipos.most_common()),
         "## Soluções em mais de uma unidade", "",
         _md(["Solução", "Presente em", "Versão por unidade", "Versões diferentes"],
             [[x[0], x[2], x[3], x[4]] for x in sol_shared[:NOTE_TABLE_MAX]]),
         *([f"… +{len(sol_shared) - NOTE_TABLE_MAX} em `Soluções federadas.csv`", ""]
           if len(sol_shared) > NOTE_TABLE_MAX else []),
         "## Consultar", "",
         "- Um componente em todas as unidades: `dvinv.py onde-existe <nome|chave|GUID> --vault A=<pasta> --vault B=<pasta>`.",
         "- Impacto dentro de uma unidade: `dvinv.py impacto <alvo> --vault <pasta da unidade>`.",
         "- Em qualquer terminal: `grep -i \"<nome>\" \"Componentes federados.csv\" \"Coincidências de nome.csv\"`.", ""]
    with open(saida / "00 Federação.md", "w", encoding="utf-8", newline="\n") as fh:
        fh.write("---\ntipo: federacao\nunidades:\n" + "".join(f"  - \"{f.label}\"\n" for f in fs)
                 + "---\n\n" + "\n".join(b))
    return r
