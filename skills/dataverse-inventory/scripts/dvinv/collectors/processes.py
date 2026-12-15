"""Workflows clássicos, business rules, actions, BPFs, cloud flows e desktop flows (tabela workflow).

Lições aplicadas:
- type eq 1 (Definition) — o registro de Activation (type 2) duplicava a contagem (infla a contagem em ~25%).
- Cloud flows (category 5) só existem aqui se forem *solution-aware*; flows criados fora de solução
  ficam invisíveis para a Web API do Dataverse (lacuna declarada no manifest).
- Dono desativado em flow = automação que pode parar quando a conexão do usuário expirar.
"""

import json
import re
from collections import Counter

from .. import secrets
from ..util import day, field_refs, fv, url_host

CATEGORY = {0: "Workflow", 1: "Dialog", 2: "Business Rule", 3: "Action", 4: "Business Process Flow",
            5: "Cloud Flow", 6: "Desktop Flow", 7: "AI Flow"}
# Ações Dataverse usam o entity set (contoso_projects); gatilhos usam o nome lógico (account).
ENTITY_RE = re.compile(r'"(?:entityName|subscriptionRequest/entityname)"\s*:\s*"([A-Za-z0-9_]+)"')


def classify_trigger(trigger):
    t = (trigger.get("type") or "").lower()
    kind = (trigger.get("kind") or "").lower()
    if t == "recurrence":
        return "Agendado"
    if t == "request" or kind in ("button", "powerappv2", "http", "teamsbot"):
        return "Instantâneo"
    return "Automatizado"


def describe_action(a):
    t = a.get("type", "?")
    inputs = a.get("inputs") or {}
    host = inputs.get("host") or {} if isinstance(inputs, dict) else {}
    params = inputs.get("parameters") or {} if isinstance(inputs, dict) else {}
    if t == "If":
        return "condição"
    if t == "Switch":
        return "switch"
    if t == "Foreach":
        return "loop (para cada)"
    if t == "Until":
        return "loop (até)"
    if t == "Scope":
        return "escopo"
    if t in ("OpenApiConnection", "ApiConnection", "OpenApiConnectionWebhook"):
        api = (host.get("apiId") or host.get("connectionName") or "").rsplit("/", 1)[-1].replace("shared_", "")
        op = host.get("operationId")
        ent = params.get("entityName")
        head = ".".join(x for x in (api, op) if x) or "conector"
        return head + (f" — {ent}" if ent else "")
    if t == "Http":
        uri = inputs.get("uri") if isinstance(inputs, dict) else None
        target = url_host(uri) if isinstance(uri, str) and uri.startswith("http") else "(URI dinâmica)"
        return " ".join(x for x in ("HTTP", inputs.get("method"), target) if x)
    if t == "Workflow":
        return "child flow"
    if t == "Response":
        return "resposta HTTP"
    if t == "Terminate":
        return f"terminar ({inputs.get('runStatus', '')})" if isinstance(inputs, dict) else "terminar"
    return t


# Campo citado de forma estruturada no XAML de workflow/action/BPF (Get/SetEntityProperty, passos do BPF)
XAML_FIELD_RE = re.compile(r'\b(?:Attribute|DataFieldName)="(\w+)"')


def parse_flow(clientdata):
    info = {"trigger": None, "trigger_detail": None, "connectors": [], "tables": [], "http_hosts": [],
            "child_flows": 0, "actions": 0, "outline": [], "action_types": {}, "conditions": 0,
            "error_handlers": 0, "max_depth": 0, "dv_trigger": None}
    try:
        cd = json.loads(clientdata)
    except Exception:  # noqa: BLE001
        return info
    props = cd.get("properties", cd)
    definition = props.get("definition") or {}
    triggers = definition.get("triggers") or {}
    if triggers:
        name, trig = next(iter(triggers.items()))
        try:  # contrato com defeito não pode derrubar a análise do resto do flow
            info["contract"] = flow_contract(definition, name, trig, clientdata)
        except Exception as e:  # noqa: BLE001
            info["contract_error"] = f"{type(e).__name__}: {e}"
        info["trigger"] = classify_trigger(trig)
        op = ((trig.get("inputs") or {}).get("host") or {}).get("operationId")
        info["trigger_detail"] = f"{name} ({op})" if op else name
        if op == "SubscribeWebhookTrigger":  # Dataverse: quando uma linha é adicionada, modificada ou excluída
            params = (trig.get("inputs") or {}).get("parameters") or {}
            info["dv_trigger"] = {"message": params.get("subscriptionRequest/message"),
                                  "filter": bool(params.get("subscriptionRequest/filteringattributes")
                                                 or params.get("subscriptionRequest/filterexpression")
                                                 or trig.get("conditions"))}
            # matriz de gatilhos por campo: tabela e colunas de filtro do gatilho (campos fora do dv_trigger para a
            # nota de mudanças não acusar "alterado" em todo flow depois de atualizar o kit)
            info["trigger_table"] = (params.get("subscriptionRequest/entityname") or "").lower() or None
            info["trigger_fields"] = sorted({a.strip().lower() for a in str(
                params.get("subscriptionRequest/filteringattributes") or "").split(",") if a.strip()})
    refs = props.get("connectionReferences") or {}
    apis = set()
    info["connrefs"] = sorted({(r.get("connection") or {}).get("connectionReferenceLogicalName")
                               for r in refs.values() if (r.get("connection") or {}).get("connectionReferenceLogicalName")})
    info["child_flow_ids"] = []
    for r in refs.values():
        api = r.get("api", {}).get("name") or r.get("apiName") or ""
        if not api and isinstance(r.get("id"), str):
            api = r["id"].rsplit("/", 1)[-1]
        if api:
            apis.add(api.replace("shared_", ""))
    info["connectors"] = sorted(apis)
    info["tables"] = sorted(set(ENTITY_RE.findall(clientdata)))

    hosts = set()
    types = Counter()

    def walk(actions, depth=0):
        for name, a in (actions or {}).items():
            info["actions"] += 1
            info["max_depth"] = max(info["max_depth"], depth)
            types[a.get("type", "?")] += 1
            if a.get("type") in ("If", "Switch"):
                info["conditions"] += 1
            # "catch" do Power Automate: ação que roda depois de Failed/TimedOut de outra
            if any(set(v or []) & {"Failed", "TimedOut"} for v in (a.get("runAfter") or {}).values()):
                info["error_handlers"] += 1
            if len(info["outline"]) < 400:
                info["outline"].append(f"{'  ' * depth}- {name.replace('_', ' ')} [{describe_action(a)}]")
            if a.get("type") == "Http":
                uri = (a.get("inputs") or {}).get("uri") or ""
                if isinstance(uri, str) and uri.startswith("http"):
                    hosts.add(url_host(uri))
                else:
                    hosts.add("(URI dinâmica)")
            if a.get("type") == "Workflow":
                info["child_flows"] += 1
                wid = (((a.get("inputs") or {}).get("host") or {}).get("workflowReferenceName"))
                if wid:
                    info["child_flow_ids"].append(wid.lower())
            walk(a.get("actions"), depth + 1)
            if (a.get("else") or {}).get("actions"):
                if len(info["outline"]) < 400:
                    info["outline"].append(f"{'  ' * (depth + 1)}- (senão)")
                walk(a["else"]["actions"], depth + 2)
            for cname, case in (a.get("cases") or {}).items():
                walk(case.get("actions"), depth + 1)
            walk((a.get("default") or {}).get("actions"), depth + 1)
    walk(definition.get("actions"))
    info["http_hosts"] = sorted(hosts)
    info["action_types"] = dict(types.most_common())
    return info


# ---- Contrato de entrada e saída (quem chama o processo: integração, teste de carga) ----
# Só nomes, tipos e obrigatoriedade: valores de exemplo e expressões do corpo nunca são gravados.
DV_MESSAGE = {1: "Create", 2: "Delete", 3: "Update", 4: "Create ou Update", 5: "Create ou Delete",
              6: "Update ou Delete", 7: "Create, Update ou Delete"}
JSON_TYPE = {"string": "String", "integer": "Integer", "number": "Number", "boolean": "Boolean", "object": "Object",
             "array": "Array"}
# Parâmetro de gatilho "Power Apps" (v1): não tem esquema, só a referência no corpo do flow
POWERAPPS_V1_RE = re.compile(r"triggerBody\(\)\??\[\s*'([^']+)'\s*\]")


def _short(text, n=160):
    t = " ".join(str(text or "").split())
    return t if len(t) <= n else t[:n - 1].rstrip() + "…"


def json_type(t):
    """`type` de JSON schema → rótulo. Aceita lista (`["string", "null"]`, comum no Power Automate)."""
    if isinstance(t, list):
        tipos = [x for x in t if isinstance(x, str) and x != "null"]
        rot = " ou ".join(JSON_TYPE.get(x, x) for x in tipos) or "?"
        return rot + (" (ou nulo)" if "null" in t and tipos else "")
    return JSON_TYPE.get(t, t) if isinstance(t, str) and t else "?"


def schema_fields(schema, out=False):
    """JSON schema (gatilho manual/HTTP, resposta) → [[nome, tipo, obrigatório, descrição]] (saída: sem obrigatório).
    O nome é a chave que vai no corpo; o título que a tela mostra fica na descrição."""
    if not isinstance(schema, dict) or not isinstance(schema.get("properties"), dict):
        return []
    req = schema.get("required")
    req = {r for r in req if isinstance(r, str)} if isinstance(req, list) else set()
    rows = []
    for k, p in schema["properties"].items():
        p = p if isinstance(p, dict) else {}
        tipo = json_type(p.get("type"))
        extra = p.get("format") or p.get("x-ms-content-hint")
        if isinstance(extra, str) and extra:
            tipo += f" ({extra})"
        items = p.get("items")
        if tipo.startswith("Array") and isinstance(items, dict) and items.get("type"):
            tipo += f" de {json_type(items['type'])}"
        title = p.get("title")
        desc = " — ".join(x for x in (_short(title, 80) if title not in (None, "", k) else "",
                                       _short(p.get("description"))) if x)
        rows.append([str(k), tipo, desc] if out else [str(k), tipo, k in req, desc])
    return rows


def status_kind(status):
    """→ "sucesso" (2xx), "erro" (outro número) ou "dinamico" (expressão ou ausente: só se sabe ao rodar)."""
    s = str(status if status is not None else "").strip()
    if not s.isdigit():
        return "dinamico"
    return "sucesso" if s.startswith("2") else "erro"


def flow_contract(definition, trig_name, trig, clientdata):
    """→ {"chamada", "entrada", "saida", "respostas", "origem"} do cloud flow."""
    trig = trig or {}
    kind = (trig.get("kind") or "").lower()
    inputs = trig.get("inputs") if isinstance(trig.get("inputs"), dict) else {}
    c = {"chamada": None, "entrada": [], "saida": [], "sucesso": [], "dinamicas": [], "respostas": [], "origem": None}
    t = (trig.get("type") or "").lower()
    if t == "request":
        if kind == "powerapp":  # Power Apps (v1): os parâmetros são criados por "Perguntar no Power Apps"
            c["chamada"] = "Power Apps (v1)"
            c["entrada"] = [[n, "String", True, "inferido de triggerBody()"]
                            for n in sorted(set(POWERAPPS_V1_RE.findall(clientdata or "")))]
            c["origem"] = "inferido"
        else:
            label = {"http": "HTTP", "button": "Manual / child flow", "powerappv2": "Power Apps (V2)",
                     "teamsbot": "Teams", "virtualagent": "Copilot Studio"}.get(kind, kind or "Request")
            method = inputs.get("method")
            path = inputs.get("relativePath")
            c["chamada"] = " ".join(x for x in (label, method, f"/{path.lstrip('/')}" if path else None) if x)
            c["entrada"] = schema_fields(inputs.get("schema"))
            c["origem"] = "esquema"
    elif t == "recurrence":
        rec = trig.get("recurrence") or {}
        c["chamada"] = f"Agendado: a cada {rec.get('interval', '?')} {rec.get('frequency', '?')}"
    else:
        op = (inputs.get("host") or {}).get("operationId")
        params = inputs.get("parameters") or {}
        if op == "SubscribeWebhookTrigger":
            msg = params.get("subscriptionRequest/message")
            tab = params.get("subscriptionRequest/entityname")
            cols = [a.strip().lower() for a in str(params.get("subscriptionRequest/filteringattributes") or "").split(",")
                    if a.strip()]
            c["chamada"] = (f"Dataverse: {DV_MESSAGE.get(msg, '?' if msg is None else msg)} de {tab or '?'}"
                            + (f", colunas de filtro: {', '.join(cols)}" if cols else ""))
            c["origem"] = "gatilho"
        else:
            c["chamada"] = f"Conector: {trig_name}" + (f" ({op})" if op else "")
    def walk(actions):
        for name, a in (actions or {}).items():
            if not isinstance(a, dict):
                continue
            if a.get("type") == "Response":
                ai = a.get("inputs") if isinstance(a.get("inputs"), dict) else {}
                fields = schema_fields(ai.get("schema"), out=True)
                if not fields and isinstance(ai.get("body"), dict):  # sem esquema: só as chaves do corpo
                    fields = [[str(k), "?", "chave do corpo"] for k in ai["body"]]
                st = ai.get("statusCode")
                c["respostas"].append([name.replace("_", " "), (a.get("kind") or "Http"),
                                       str(st) if st not in (None, "") else None, fields])
            walk(a.get("actions"))
            walk((a.get("else") or {}).get("actions"))
            for case in (a.get("cases") or {}).values():
                walk((case or {}).get("actions") if isinstance(case, dict) else None)
            walk((a.get("default") or {}).get("actions"))
    walk((definition or {}).get("actions"))
    c["saida"], c["sucesso"], c["dinamicas"] = classifica_respostas(c["respostas"])
    return c


def classifica_respostas(respostas):
    """→ (saída, sucesso, dinâmicas). Saída = campos das respostas 2xx fixas; erro (4xx/5xx) e status por
    expressão (pode ser 200 ou 500) ficam de fora. Campo com tipos diferentes entre respostas 2xx (ramos do flow)
    mostra os dois. Usada também no render, para snapshot de versão anterior do kit."""
    saida, sucesso, dinamicas, por_nome = [], [], [], {}
    for nome, _, st, fields in respostas:
        kind = status_kind(st)
        if kind == "dinamico":
            dinamicas.append(nome)
        if kind != "sucesso":
            continue
        sucesso.append(nome)
        for n, t, d in fields or []:
            if n not in por_nome:
                por_nome[n] = [n, t, d]
                saida.append(por_nome[n])
            elif t not in por_nome[n][1].split(" ou "):
                por_nome[n][1] += f" ou {t}"
    return saida, sucesso, dinamicas


def action_message(w):
    """→ (nome da mensagem da Web API, veio do sdkmessage?). A mensagem da Action clássica é a do `sdkmessage`
    ligado ao workflow (`contoso_Buscar`); o `uniquename` do workflow vem sem o prefixo do publicador e só serve
    de reserva."""
    sdk = fv(w, "_sdkmessageid_value")
    return (sdk, True) if sdk else (w.get("uniquename"), False)


XAML_PROP_RE = re.compile(r'<x:Property\s+Name="([^"]+)"\s+Type="(In|Out)Argument\(([^"]*)\)"\s*>(.*?)</x:Property>', re.S)
XAML_ATTR_RE = re.compile(r'Argument(\w+)Attribute\s+Value="([^"]*)"')
XAML_TYPE = {"x:String": "String", "x:Int32": "Integer", "x:Boolean": "Boolean", "s:DateTime": "DateTime",
             "x:Decimal": "Decimal", "x:Double": "Float", "mxs:EntityReference": "EntityReference",
             "mxs:Entity": "Entity", "mxs:EntityCollection": "EntityCollection", "mxs:Money": "Money",
             "mxs:OptionSetValue": "Picklist"}


def xaml_arguments(xaml):
    """Argumentos de Action clássica (XAML `x:Members`) → (entrada, saída).
    Entrada: [[nome, tipo, obrigatório, descrição]]; saída: [[nome, tipo, descrição]]. `InputEntities` e
    `CreatedEntities` (internos, sem ArgumentDirection) ficam de fora; Target (ação vinculada) fica."""
    ent, sai = [], []
    for name, direction, typ, body in XAML_PROP_RE.findall(xaml or ""):
        attrs = dict(XAML_ATTR_RE.findall(body))
        if "Direction" not in attrs:
            continue
        tipo = XAML_TYPE.get(typ.strip(), typ.strip().split(":")[-1] or "?")
        if attrs.get("Entity"):
            tipo += f" ({attrs['Entity']})"
        desc = _short(attrs.get("Description"))
        if attrs.get("Target") == "True":
            desc = " — ".join(x for x in ("registro da ação vinculada", desc) if x)
        if direction == "In" and attrs.get("Direction", "Input") != "Output":
            ent.append([name, tipo, attrs.get("Required") == "True", desc])
        else:
            sai.append([name, tipo, desc])
    return ent, sai


def collect_processes(ctx):
    c, scope, cfg = ctx.client, ctx.scope, ctx.cfg
    select = ("workflowid,name,uniquename,category,type,statecode,statuscode,mode,scope,primaryentity,ismanaged,"
              "createdon,modifiedon,triggeroncreate,triggerondelete,triggeronupdateattributelist,ondemand,"
              "subprocess,_ownerid_value,_modifiedby_value,description")
    # _sdkmessageid_value: na Action clássica, a mensagem da Web API (com o prefixo do publicador; o uniquename do
    # workflow vem sem). Coluna recusada (versão/região): segue sem ela.
    tail_ = "&$expand=owninguser($select=fullname,domainname,isdisabled)&$filter=type eq 1 or category eq 5"
    rows = c.get_first_ok(f"workflows?$select={select},_sdkmessageid_value{tail_}", f"workflows?$select={select}{tail_}")
    set_to_logical = {t.get("entityset"): t["logical"] for t in ctx.data.get("tables", []) if t.get("entityset")}
    known_fields = {c["logical"] for t in ctx.data.get("tables", []) for c in t.get("columns", []) if c.get("custom")}
    # nativas (name, statuscode…) só pela referência estruturada do XAML: o nome solto daria ruído demais
    all_fields = {c["logical"] for t in ctx.data.get("tables", []) for c in t.get("columns", [])}
    # nomes citáveis em definições: variáveis de ambiente e Custom APIs (para a matriz de dependências)
    alm = ctx.data.get("alm") or {}
    envvar_names = {e["name"].lower(): e["name"] for e in alm.get("envvars") or []}
    api_names = {a["unique"].lower(): a["unique"] for a in ctx.data.get("customapis") or []}

    def named_refs(text):
        toks = set(field_refs(text, set(envvar_names) | set(api_names)))
        return (sorted(envvar_names[t] for t in toks if t in envvar_names),
                sorted(api_names[t] for t in toks if t in api_names))
    # Definições (clientdata/xaml) em lotes — uma chamada por processo custava minutos em orgs grandes.
    defs = {}
    if cfg.deep.get("flow_definitions") or cfg.deep.get("process_definitions"):
        want = []
        for w in rows:
            cat = w.get("category")
            ent_ = w.get("primaryentity")
            r_ = scope.reason(w.get("name"), w.get("ismanaged"), w["workflowid"], by_origin=True) or (
                ent_ in scope.tables and w.get("ismanaged") is False)
            if r_ and ((cat == 5 and cfg.deep.get("flow_definitions")) or
                       (cat in (0, 2, 3, 4) and cfg.deep.get("process_definitions"))):
                want.append(w["workflowid"])
        defs = c.get_many("workflows", "workflowid", want, "clientdata,xaml", batch=5, label="definição dos processos")
    out = []
    for w in rows:
        ent = w.get("primaryentity")
        ent = None if ent in (None, "none") else ent
        reason = scope.reason(w.get("name"), w.get("ismanaged"), w["workflowid"], by_origin=True)
        if not reason and ent in scope.tables and w.get("ismanaged") is False:
            reason = "table"
        if not reason:
            continue
        cat = w.get("category")
        ou = w.get("owninguser") or {}
        owner_type = w.get("_ownerid_value@Microsoft.Dynamics.CRM.lookuplogicalname")
        rec = {
            "id": w["workflowid"], "name": w.get("name"), "unique": w.get("uniquename"),
            "category": CATEGORY.get(cat, fv(w, "category") or str(cat)),
            "entity": ent, "state": fv(w, "statecode") or w.get("statecode"),
            "active": w.get("statecode") == 1, "managed": w.get("ismanaged"),
            "mode": ("Tempo real (síncrono)" if w.get("mode") == 1 else "Segundo plano") if cat == 0 else None,
            "on_create": w.get("triggeroncreate"), "on_delete": w.get("triggerondelete"),
            "on_update": w.get("triggeronupdateattributelist"), "on_demand": w.get("ondemand"),
            "child": w.get("subprocess"),
            "created": day(w.get("createdon")), "modified": day(w.get("modifiedon")),
            "owner": fv(w, "_ownerid_value") or ou.get("fullname"),
            "owner_kind": "Equipe" if owner_type == "team" else "Usuário",
            "owner_disabled": bool(ou.get("isdisabled")),
            "modified_by": fv(w, "_modifiedby_value"),
            "description": w.get("description"), "scope_reason": reason,
            "solutions": scope.solutions_of(w["workflowid"]),
        }
        if cat == 5 and cfg.deep.get("flow_definitions"):
            try:
                d = defs.get(w["workflowid"].lower())
                if d is None:
                    raise RuntimeError("não retornado pela API")
                cdata = d.get("clientdata") or ""
                rec.update(parse_flow(cdata))
                if rec.get("contract_error"):
                    ctx.gap("processes", f"contrato do flow {w.get('name')}", rec.pop("contract_error"))
                rec["tables"] = sorted({set_to_logical.get(t, t) for t in rec["tables"]})
                rec["field_refs"] = field_refs(cdata, known_fields)
                rec["envvar_refs"], rec["customapi_refs"] = named_refs(cdata)
                rec["secret_hits"] = secrets.scan(cdata)
            except Exception as e:  # noqa: BLE001
                ctx.gap("processes", f"definição do flow {w.get('name')}", e)
        if cat in (0, 2, 3, 4) and cfg.deep.get("process_definitions"):
            # XAML (workflow/action/BPF) e clientdata (business rule) citam os campos que o processo lê/grava.
            try:
                d = defs.get(w["workflowid"].lower())
                if d is None:
                    raise RuntimeError("não retornado pela API")
                text = (d.get("xaml") or "") + (d.get("clientdata") or "")
                rec["field_refs"] = sorted(set(field_refs(text, known_fields))
                                           | {a.lower() for a in XAML_FIELD_RE.findall(d.get("xaml") or "")
                                              if a.lower() in all_fields})
                rec["secret_hits"] = secrets.scan(text)
                rec["envvar_refs"], rec["customapi_refs"] = named_refs(text)
                if cat == 3:  # Action clássica: argumentos de entrada e saída do XAML
                    try:
                        ent, sai = xaml_arguments(d.get("xaml"))
                        msg, completa = action_message(w)
                        rec["contract"] = {"chamada": "Action (POST)", "mensagem": msg, "mensagem_completa": completa,
                                           "entrada": ent, "saida": sai, "sucesso": [], "respostas": [],
                                           "origem": "xaml"}
                    except Exception as e:  # noqa: BLE001
                        ctx.gap("processes", f"contrato de {w.get('name')}", e)
            except Exception as e:  # noqa: BLE001
                ctx.gap("processes", f"definição de {w.get('name')}", e)
        if w.get("triggeronupdateattributelist"):
            rec["field_refs"] = sorted(set(rec.get("field_refs") or []) |
                                       {f.strip().lower() for f in w["triggeronupdateattributelist"].split(",")})
        out.append(rec)

    by_cat = {}
    for r in out:
        by_cat[r["category"]] = by_cat.get(r["category"], 0) + 1
    ctx.stats["processes"] = {"org_definitions": len(rows), "scope": len(out), "by_category": by_cat}
    ctx.gap("processes", "cloud flows fora de solução",
            "flows não solution-aware não aparecem na tabela workflow — inventariar via Power Platform admin/PAC CLI",
            kind="limitação")
    ctx.data["processes"] = sorted(out, key=lambda x: (x["category"], x["entity"] or "", x["name"] or ""))
