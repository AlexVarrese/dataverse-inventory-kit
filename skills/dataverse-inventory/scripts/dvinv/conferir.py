"""conferir: compara o vault de um ambiente antes e depois de uma publicação, para o piloto e para a primeira
publicação num vault com curadoria. Só lê.

- Notas por chave: chaves que sumiram (com e sem curadoria) e chaves novas.
- Curadoria: cada nota com curadoria antes (property preservada mudada pelo analista ou texto abaixo do marcador)
  precisa estar, com o mesmo valor e o mesmo texto, numa nota da mesma chave depois — na nota ativa ou numa órfã.
- Links manuais: destinos escritos por pessoas (notas do time e texto abaixo do marcador) que resolviam antes e não
  resolvem depois (redirecionamento conta como resolvido), e os que passaram a abrir outro componente sem o aviso
  de nome reaproveitado (`nome_anterior`). A identidade de um redirecionamento é o `para` dele.
- Derivados (opcional): `findings.json` e `dependencies.json` presentes e quantos itens têm.

Problema (curadoria perdida, link quebrado pela publicação, derivado ausente) → código de saída 1.
"""

import json
from pathlib import Path

from .render.obsidian import (CURATION_PROPS, GENERATED_DEFAULTS, MANUAL, REDIRECT, _curated, _link_targets,
                              split_frontmatter)


def _root_of(env_dir):
    """Raiz do vault (de onde os links partem): a pasta acima de Dataverse/<AMB>, ou a mãe da pasta do ambiente."""
    env_dir = Path(env_dir)
    return env_dir.parent.parent if env_dir.parent.name == "Dataverse" else env_dir.parent


def _manual(body):
    if MANUAL not in body:
        return ""
    return body.split(MANUAL, 1)[1].replace("## Notas do analista", "", 1).strip()


def notas(env_dir):
    """chave → [(caminho relativo, props, texto manual)] das notas do dvinv com `chave`."""
    out = {}
    env_dir = Path(env_dir)
    for p in sorted(env_dir.rglob("*.md")):
        if any(x.startswith(".") for x in p.relative_to(env_dir).parts):
            continue
        props, body = split_frontmatter(p.read_text(encoding="utf-8", errors="replace"))
        if isinstance(props, dict) and props.get("chave"):
            out.setdefault(str(props["chave"]), []).append((p.relative_to(env_dir).as_posix(), props, body))
    return out


def _resolve(targets, root):
    """Destinos que não apontam para nenhuma nota existente na raiz do vault."""
    existing = {p.relative_to(root).as_posix()[:-3].lower() for p in Path(root).rglob("*.md")
                if not any(x.startswith(".") for x in p.relative_to(root).parts)}
    return {t for t in targets if t and t not in existing and not any(e.endswith("/" + t) for e in existing)}


def _identities(root):
    """caminho (sem .md, minúsculo) → (componente, nome_anterior): `chave` da nota, ou `para` do redirecionamento."""
    out = {}
    for p in Path(root).rglob("*.md"):
        rel = p.relative_to(root)
        if any(x.startswith(".") for x in rel.parts):
            continue
        with open(p, encoding="utf-8", errors="replace") as fh:
            props, _ = split_frontmatter(fh.read(8192))
        if not isinstance(props, dict):
            continue
        ident = props.get("para") if props.get("tipo") == REDIRECT else props.get("chave")
        if ident:
            out[rel.as_posix()[:-3].lower()] = (str(ident), str(props.get("nome_anterior") or ""))
    return out


def _who(ids, t):
    return {v for k, v in ids.items() if k == t or k.endswith("/" + t)}


def _derived(d):
    out = {}
    for name in ("findings", "dependencies"):
        p = Path(d) / f"{name}.json" if d else None
        if not p or not p.exists():
            out[name] = None
            continue
        data = json.loads(p.read_text(encoding="utf-8"))
        out[name] = len(data.get("edges", [])) if isinstance(data, dict) else len(data)
    return out


def compare(antes, depois, derivados_antes=None, derivados_depois=None):
    a, b = notas(antes), notas(depois)
    rep = {"notas_antes": sum(len(x) for x in a.values()), "notas_depois": sum(len(x) for x in b.values()),
           "chaves_sumiram": [], "chaves_novas": sorted(set(b) - set(a)), "curadoria_perdida": [],
           "links_quebrados": [], "links_trocaram": [], "derivados": {}}
    for key in sorted(set(a) - set(b)):
        rep["chaves_sumiram"].append((key, any(_curated(p, body) for _, p, body in a[key])))
    for key, lst in sorted(a.items()):
        for rel, props, body in lst:
            if not _curated(props, body):
                continue
            depois_ = b.get(key) or []
            juntos_props = {}
            for _, p2, _ in depois_:
                for k in CURATION_PROPS:
                    if p2.get(k) not in (None, "", []):
                        juntos_props.setdefault(k, set()).add(str(p2[k]))
            texto = "\n".join(_manual(b2) for _, _, b2 in depois_)
            faltou = [f"property {k}={props[k]}" for k in sorted(CURATION_PROPS)
                      if props.get(k) not in (None, "", [], GENERATED_DEFAULTS.get(k))
                      and str(props[k]) not in juntos_props.get(k, set())
                      and f"`{k}` na outra nota: {props[k]}" not in texto]
            manual = _manual(body)
            if manual and manual not in texto:
                faltou.append("texto do analista")
            if faltou:
                rep["curadoria_perdida"].append((key, rel, faltou))
    ra, rb = _root_of(antes), _root_of(depois)
    ta = _link_targets([(ra, None, ra)], set())
    tb = _link_targets([(rb, None, rb)], set())
    rep["links_quebrados"] = sorted(_resolve(tb, rb) - _resolve(ta, ra))
    # link que abria um componente e passou a abrir outro sem o aviso de nome reaproveitado
    ia, ib = _identities(ra), _identities(rb)
    for t in sorted(ta & tb):
        antes_, depois_ = {i for i, _ in _who(ia, t)}, _who(ib, t)
        if not antes_ or not depois_ or antes_ & {i for i, _ in depois_}:
            continue
        if any(na in antes_ for _, na in depois_):
            continue  # sinalizado na nota nova (nome_anterior)
        rep["links_trocaram"].append((t, sorted(antes_), sorted(i for i, _ in depois_)))
    if derivados_antes or derivados_depois:
        rep["derivados"] = {"antes": _derived(derivados_antes), "depois": _derived(derivados_depois)}
    return rep


def problems(rep):
    out = []
    if rep["curadoria_perdida"]:
        out.append(f"{len(rep['curadoria_perdida'])} nota(s) com curadoria perdida")
    if rep["links_quebrados"]:
        out.append(f"{len(rep['links_quebrados'])} link(s) manual(is) quebrado(s) pela publicação")
    if rep.get("links_trocaram"):
        out.append(f"{len(rep['links_trocaram'])} link(s) manual(is) passaram a abrir outro componente sem aviso")
    dep = (rep.get("derivados") or {}).get("depois") or {}
    if rep.get("derivados") and any(v is None for v in dep.values()):
        out.append("derivado ausente depois da publicação")
    return out


def text(rep):
    lines = [f"Notas do dvinv: {rep['notas_antes']} antes · {rep['notas_depois']} depois",
             f"Chaves novas: {len(rep['chaves_novas'])} · chaves que sumiram: {len(rep['chaves_sumiram'])} "
             f"({sum(1 for _, c in rep['chaves_sumiram'] if c)} com curadoria)"]
    for key, rel, faltou in rep["curadoria_perdida"][:50]:
        lines.append(f"  CURADORIA PERDIDA {key} ({rel}): {', '.join(faltou)}")
    for t in rep["links_quebrados"][:50]:
        lines.append(f"  LINK QUEBRADO [[{t}]]")
    for t, a, b in rep["links_trocaram"][:50]:
        lines.append(f"  LINK TROCOU DE COMPONENTE [[{t}]]: {', '.join(a)} → {', '.join(b)}")
    if rep.get("derivados"):
        lines.append(f"Derivados antes {rep['derivados']['antes']} · depois {rep['derivados']['depois']}")
    pr = problems(rep)
    lines.append("Resultado: " + ("; ".join(pr) if pr else "nada perdido"))
    return "\n".join(lines)
