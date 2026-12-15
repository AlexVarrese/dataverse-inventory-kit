"""Regressões dos defeitos P0/P1 (0.5.0). Offline, só stdlib + o fixture fictício de test_pipeline.

Uso: python3 tests/test_regressao_p0.py   (ou python3 -m unittest tests/test_regressao_p0.py)
"""

import contextlib
import io
import json
import re
import shutil
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "scripts"))

import yaml  # noqa: E402

import test_pipeline as tp  # noqa: E402
from dvinv import auth as auth_mod  # noqa: E402
from dvinv import config as config_mod  # noqa: E402
from dvinv import findings as findings_mod  # noqa: E402
from dvinv import secrets  # noqa: E402
from dvinv import snapshot as snapshot_mod  # noqa: E402
from dvinv.client import Client, DataverseError, UnsafeUrlError  # noqa: E402
from dvinv.collectors import Context, run  # noqa: E402
from dvinv.collectors import usage as usage_mod  # noqa: E402
from dvinv.render import obsidian  # noqa: E402
from dvinv.scope import Scope  # noqa: E402

G = tp.G

# ------------------------------------------------------------------------------------------------
# Vetores de segredo (valores fictícios). Cada valor carrega o marcador FAKE para a busca final.
SECRET_VECTORS = {
    "HTML com entidades": '<script>var cfg = {&quot;apiKey&quot;: &quot;FAKEhtmlkey0001&quot;};</script>',
    "HTML com dupla codificação": '<p>password = &amp;quot;FAKEhtmlkey0002&amp;quot;;</p>',
    "query api_key": "https://api.contoso.example/v1/orders?api_key=FAKEapikey0001&page=2",
    "query access_token": "https://app.contoso.example/cb?state=x&access_token=FAKEaccess0002",
    "query client_secret": "https://login.contoso.example/t?client_id=abc&client_secret=FAKEclisec0003",
    "header x-functions-key (linha)": "x-functions-key: FAKEfunckey0004",
    "header x-functions-key (JSON)": '{"x-functions-key": "FAKEfunckey0005"}',
    "header Ocp-Apim (JS)": 'xhr.setRequestHeader("Ocp-Apim-Subscription-Key", "FAKEapim0006");',
    "header Ocp-Apim (linha)": "Ocp-Apim-Subscription-Key: FAKEapim0007",
    "userinfo em URL": "https://svcuser:FAKEpass0008@erp.contoso.example/api",
    "var token": "var token = 'FAKEtoken0009';",
    "YAML password": "password: FAKEyaml0010",
    "JSON apiKey": '{"apiKey": "FAKEjson0011"}',
    "query pwd": "https://x.contoso.example/?user=a&pwd=FAKEpwd0012",
    "query code curto": "https://fn.contoso.example/api/x?code=FAKEc13",
    "Authorization Basic": 'headers: {"Authorization": "Basic RkFLRWJhc2ljMDAxNA=="}',
    "Authorization Bearer curto": '"Authorization": "Bearer FAKEbear15"',
    ".env": "CLIENT_SECRET=FAKEenv0016",
    "curl -H x-api-key": 'curl -H "x-api-key: FAKEcurl0017" https://x.contoso.example',
    "query refresh_token": "https://x.contoso.example/?refresh_token=FAKErefresh18",
    "query subscription-key": "https://x.contoso.example/?subscription-key=FAKEsub0019",
    "template literal accessToken": "const accessToken = `FAKEtpl0020`;",
    "query sig": "https://x.blob.core.windows.net/c?sv=2020&sig=FAKEsig0021",
}
SECRET_RE = re.compile(r"FAKE[A-Za-z]*\d+|RkFLRWJhc2lj")
NOT_SECRETS = [
    "var t = tokenize(input);", "var tokenizer = new Tokenizer();", "if (token === undefined) {}",
    "$filter=statuscode eq 1", "fetch(url, {credentials: 'include'})", '"Authorization": "Bearer " + token',
    "Basic authentication is used", "Bearer token required", "var url = base + '?code=' + code;",
    "token = getToken();", '"secret_hits": []', "xhr.setRequestHeader('Authorization: Bearer ' + t);",
]


def all_text_under(root):
    """Texto de todos os arquivos (zip descompactados) — para procurar vazamento."""
    out = []
    for p in Path(root).rglob("*"):
        if not p.is_file():
            continue
        if p.suffix == ".zip":
            with zipfile.ZipFile(p) as z:
                out += [(f"{p}!{n}", z.read(n).decode("utf-8", "replace")) for n in z.namelist()]
        elif p.suffix != ".dll":
            out.append((str(p), p.read_text(encoding="utf-8", errors="replace")))
    return out


@contextlib.contextmanager
def patched_route(fn):
    """fn(path) → resultado, ou None para cair no fixture padrão."""
    orig = tp.route

    def wrapper(path):
        res = fn(urllib_unquote(path))
        return orig(path) if res is None else res
    tp.route = wrapper
    try:
        yield
    finally:
        tp.route = orig


def urllib_unquote(p):
    import urllib.parse
    return urllib.parse.unquote(p)


class Env:
    """Diretório temporário com inventory.yaml + repositório fictício (igual ao test_pipeline)."""

    def __init__(self, repos=True, extra=None):
        self.tmp = Path(tempfile.mkdtemp(prefix="dvinv-reg-"))
        repo = self.tmp / "repo"
        (repo / "JavaScript").mkdir(parents=True)
        (repo / "Plugins").mkdir()
        (repo / "JavaScript" / "unused.js").write_text("function nobodyCallsMe(){}\n")
        (repo / "Plugins" / "AccountPre.cs").write_text(
            "namespace Contoso.Plugins { public class AccountPre : IPlugin { public void Execute(IServiceProvider s) {"
            " var x = entity[\"contoso_name\"]; } } }")
        data = {
            "environment": {"name": "CONTOSO-PRD", "url": "https://contoso.crm.dynamics.com"},
            "scope": {"prefixes": ["contoso_"], "solutions": ["ContosoCore"]},
            "output": {"raw_dir": "out/_raw", "vault_root": "vault", "vault_folder": "Dataverse/CONTOSO-PRD"},
        }
        if repos:
            data["repos"] = [{"path": "repo", "kind": "any", "name": "contoso-crm"}]
        data.update(extra or {})
        (self.tmp / "inventory.yaml").write_text(yaml.safe_dump(data))

    def cfg(self, overrides=None):
        cfg = config_mod.load(self.tmp / "inventory.yaml", dict({"deep_all": True}, **(overrides or {})))
        cfg.deep["plugin_binaries"] = False
        return cfg

    def extract(self, cfg, only=None):
        ctx = Context(cfg, tp.FakeClient(cfg, credential=None), Scope(cfg))
        ctx.client._bearer = lambda: "fake"
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            manifest = run(ctx, only)
        return ctx, manifest, buf.getvalue()

    def render(self, cfg, snapshot=None):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            v = obsidian.render(cfg, snapshot)
        return v, buf.getvalue()

    def close(self):
        shutil.rmtree(self.tmp, ignore_errors=True)


def fu_fields(snap):
    return {t["table"]: {f["logical"]: f for f in t["fields"]}
            for t in json.loads((Path(snap) / "field_usage.json").read_text())}


# ================================================================================================
class TestP001SnapshotIsolado(unittest.TestCase):
    def setUp(self):
        self.env = Env()

    def tearDown(self):
        self.env.close()

    def test_coletor_que_falha_nao_reaproveita_json_do_run_anterior(self):
        cfg = self.env.cfg()
        ctx1, m1, _ = self.env.extract(cfg)
        snap1 = ctx1.snapshot_dir
        self.assertTrue((snap1 / "views.json").exists())
        v1, _ = self.env.render(cfg)
        note = cfg.vault_dir / "Tabelas" / "contoso_project.md"
        self.assertIn("Projetos ativos", note.read_text())

        def fail_views(p):
            if p.startswith("savedqueries"):
                raise DataverseError(500, p, '{"error":{"message":"falha simulada em views"}}')
        with patched_route(fail_views):
            ctx2, m2, out2 = self.env.extract(cfg)
        snap2 = ctx2.snapshot_dir
        self.assertNotEqual(snap1, snap2)
        self.assertTrue(snap1.exists() and snap2.exists(), "snapshots do mesmo dia devem coexistir")
        self.assertEqual(m2["collectors"]["views"]["status"], "falhou")
        self.assertEqual(m2["collectors"]["views"]["arquivos"], [])
        self.assertNotIn("views.json", m2["files"])
        self.assertFalse((snap2 / "views.json").exists())
        self.assertTrue(any(g["collector"] == "views" and g["what"] == "coletor inteiro" for g in m2["gaps"]))

        d2 = snapshot_mod.load(snapshot_mod.resolve(cfg.raw_dir))
        self.assertEqual(d2["manifest"]["run_id"], m2["run_id"], "render deve usar o último snapshot íntegro")
        self.assertNotIn("views", d2, "dado de views do 1º run vazou para o 2º")

        v2, _ = self.env.render(cfg)
        self.assertEqual(v2.snapshot, snap2)
        self.assertNotIn("Projetos ativos", note.read_text(), "nota renderizada com view do run anterior")
        amb = (cfg.vault_dir / "01 Ambiente.md").read_text()
        self.assertRegex(amb, r"\| views \| falhou \|")
        self.assertIn("falha simulada em views", amb)
        # views é fonte da matriz de uso: sem ela nada pode ser candidato
        fu = fu_fields(snap2)
        self.assertEqual(fu["account"]["contoso_legacy"]["bucket"], "inconclusivo")
        self.assertTrue(any("views: falhou" in r for r in fu["account"]["contoso_legacy"]["inconclusive_reasons"]))
        # derivados ficam fora do snapshot, um diretório por run
        self.assertFalse((snap2 / "findings.json").exists())
        self.assertTrue((cfg.derived_dir / m1["run_id"] / "findings.json").exists())
        self.assertTrue((cfg.derived_dir / m2["run_id"] / "findings.json").exists())
        ok, probs = snapshot_mod.verify(snap1)
        self.assertTrue(ok, probs)  # o render não escreve no snapshot

    def test_snapshot_adulterado_e_ignorado(self):
        cfg = self.env.cfg()
        ctx1, m1, _ = self.env.extract(cfg)
        ctx2, m2, _ = self.env.extract(cfg)
        (ctx2.snapshot_dir / "tables.json").write_text("[]")
        buf = io.StringIO()
        with contextlib.redirect_stderr(buf):
            self.assertEqual(snapshot_mod.resolve(cfg.raw_dir), ctx1.snapshot_dir)
        self.assertIn("sha256", buf.getvalue())
        with self.assertRaises(SystemExit):
            snapshot_mod.load(ctx2.snapshot_dir)

    def test_mesmo_segundo_nao_colide_e_staging_some_em_falha(self):
        root = self.env.tmp / "snaps"
        a = snapshot_mod.Staging(root, run_id="20261009T203200Z")
        a.write_json("x", {"v": 1})
        pa, _ = a.publish({})
        b = snapshot_mod.Staging(root, run_id="20261009T203200Z")
        b.write_json("x", {"v": 2})
        pb, _ = b.publish({})
        self.assertEqual((pa.name, pb.name), ("20261009T203200Z", "20261009T203200Z-2"))
        # interrupção no meio da extração: nenhum snapshot novo, nenhum staging sobrando
        cfg = self.env.cfg()
        before = set(p.name for p in snapshot_mod.list_snapshots(cfg.raw_dir))

        def boom(p):
            if p.startswith("pluginassemblies"):
                raise KeyboardInterrupt
        with patched_route(boom), self.assertRaises(KeyboardInterrupt):
            self.env.extract(cfg)
        self.assertEqual(set(p.name for p in snapshot_mod.list_snapshots(cfg.raw_dir)), before)
        self.assertEqual(list(cfg.raw_dir.glob(".staging-*")) if cfg.raw_dir.exists() else [], [])

    def test_only_registra_nao_executado(self):
        cfg = self.env.cfg()
        ctx, m, _ = self.env.extract(cfg, ["views"])
        self.assertEqual(m["collectors"]["plugins"]["status"], "nao-executado")
        self.assertTrue(any(g["collector"] == "plugins" and g["kind"] == "nao-executado" for g in m["gaps"]))
        self.assertFalse((ctx.snapshot_dir / "plugins.json").exists())


# ================================================================================================
class TestP002Segredos(unittest.TestCase):
    def test_vetores_redigidos_e_scanner_limpo(self):
        for name, text in SECRET_VECTORS.items():
            red = secrets.redact(text)
            self.assertIsNone(SECRET_RE.search(red), f"{name}: {red}")
            self.assertTrue(secrets.scan(text), f"{name}: scan não detectou")
            self.assertEqual(secrets.scan(red), [], f"{name}: scanner acusa texto já redigido")
            self.assertEqual(secrets.redact(red), red, f"{name}: redação não é idempotente")
        for text in NOT_SECRETS:
            self.assertEqual(secrets.redact(text), text, f"falso positivo: {text}")

    def test_redacao_estruturada_por_chave(self):
        t = secrets.redact_tree({"headers": {"x-functions-key": "abc", "Ocp-Apim-Subscription-Key": "def",
                                             "Content-Type": "application/json"},
                                 "publickeytoken": "31bf3856ad364e35", "secret_hits": [], "clientSecret": "zz"})
        self.assertEqual(t["headers"]["x-functions-key"], secrets.REDACTED)
        self.assertEqual(t["headers"]["Ocp-Apim-Subscription-Key"], secrets.REDACTED)
        self.assertEqual(t["headers"]["Content-Type"], "application/json")
        self.assertEqual(t["publickeytoken"], "31bf3856ad364e35")
        self.assertEqual(t["clientSecret"], secrets.REDACTED)

    def test_public_key_token_do_assembly_nao_bloqueia_mas_so_no_formato_dotnet(self):
        # ESAB-TEST 2026-10-14: 6 assemblies assinados abortaram o snapshot (falso positivo desde a 0.5.0)
        import json as _json
        ok = _json.dumps({"publickeytoken": "31bf3856ad364e35"}, indent=1)
        self.assertEqual(secrets.scan(ok), [])
        self.assertEqual(secrets.scan('"PublicKeyToken": "5AB6C1D2E3F40718"'), [])
        # continua barrando: valor fora do formato, outro nome terminado em token, nome com prefixo
        for txt in ('"publickeytoken": "Sup3rS3cretValue"', '"publickeytoken": "31bf3856ad364e35aa"',
                    '"apitoken": "31bf3856ad364e35"', '"accesstoken": "31bf3856ad364e35"',
                    '"x.publickeytoken": "31bf3856ad364e35"'):
            self.assertTrue(secrets.scan(txt), f"deveria acusar: {txt}")

    def test_nenhum_vetor_em_nenhuma_saida_nem_no_console(self):
        env = Env()
        try:
            js = tp.JS_ACCOUNT + "\n" + "\n".join(SECRET_VECTORS.values()) + "\n"
            flow = json.loads(json.dumps(tp.FLOW))
            acts = flow["properties"]["definition"]["actions"]
            acts["Chama_API"] = {"type": "Http", "inputs": {
                "uri": "https://svcuser:FAKEpass0008@erp.contoso.example/api?api_key=FAKEapikey0001",
                "headers": {"x-functions-key": "FAKEfunckey0005", "Ocp-Apim-Subscription-Key": "FAKEapim0007"}}}
            err_body = json.dumps({"error": {"message": "Forbidden em https://x.contoso.example/?access_token="
                                             "FAKEaccess0002&client_secret=FAKEclisec0003 (x-functions-key: FAKEfunckey0004)"}})

            def inject(p):
                if re.match(r"webresourceset\(" + re.escape(G(40)), p):
                    import base64
                    return {"content": base64.b64encode(js.encode()).decode()}
                if re.match(r"workflows\(" + re.escape(G(50)), p):
                    return {"clientdata": json.dumps(flow), "xaml": None}
                if p.startswith("canvasapps"):
                    raise DataverseError(403, p, err_body)
                if p.startswith("environmentvariabledefinitions"):
                    return [{"environmentvariabledefinitionid": G(130), "schemaname": "contoso_ErpUrl", "type": 100000000,
                             "defaultvalue": "https://erp.contoso.example/?code=FAKEc13", "ismanaged": False,
                             "environmentvariabledefinition_environmentvariablevalue": [
                                 {"value": "https://svcuser:FAKEpass0008@erp.contoso.example/"}]}]
                if p.startswith("serviceendpoints"):
                    raise DataverseError(400, p, "falhou ao ler https://x.contoso.example/?pwd=FAKEpwd0012")
            cfg = env.cfg()
            with patched_route(inject):
                ctx, manifest, console = env.extract(cfg)
                v, console2 = env.render(cfg)
            leaks = [(f, m.group(0)) for f, text in all_text_under(env.tmp / "out") + all_text_under(env.tmp / "vault")
                     for m in SECRET_RE.finditer(text)]
            self.assertEqual(leaks, [], f"segredo em arquivo de saída: {leaks[:5]}")
            self.assertIsNone(SECRET_RE.search(console + console2), "segredo no console")
            self.assertIsNone(SECRET_RE.search(json.dumps(manifest["gaps"], ensure_ascii=False)), "segredo nas lacunas")
            gaps = {g["collector"]: g for g in manifest["gaps"]}
            self.assertIn(secrets.REDACTED, gaps["apps"]["error"])  # a lacuna existe, só sem o valor
            self.assertEqual(manifest["collectors"]["serviceendpoints"]["status"], "falhou")
            # o achado de segredo continua apontando o web resource (sem o valor)
            fnd = {f["id"]: f for f in json.loads((v.derived_dir / "findings.json").read_text())}
            self.assertIn("SEC-01", fnd)
            self.assertEqual(secrets.scan_paths([env.tmp / "out", env.tmp / "vault"]), [])
        finally:
            env.close()

    def test_vazamento_no_render_e_redigido_e_vault_publicado(self):
        """Caminho de código que esqueceu de redigir: o vault sai mesmo assim, com o valor redigido no lugar; se nem
        isso der, a nota vira aviso. Em nenhum caso o valor chega ao vault ou aos derivados."""
        from unittest import mock
        env = Env()
        try:
            cfg = env.cfg()
            env.extract(cfg)
            env.render(cfg)
            orig = findings_mod.compute

            def leaky(d):  # simula um caminho de código que esqueceu de redigir
                out = orig(d)
                out[0] = dict(out[0], detail='config: password="FAKEleak0099"')
                return out
            obsidian.findings_mod.compute = leaky
            try:
                v, out = env.render(cfg)
                self.assertIn("varredura do vault", out)
                with mock.patch.object(secrets, "sanitize_file", lambda p: False):  # limpeza no lugar também falha
                    v2, out2 = env.render(cfg)
            finally:
                obsidian.findings_mod.compute = orig
            self.assertIn("substituído(s)/removido(s)", out2)
            self.assertFalse(any("FAKEleak0099" in t for _, t in all_text_under(env.tmp / "vault")))
            self.assertFalse(any("FAKEleak0099" in t for _, t in all_text_under(cfg.derived_dir)))
            self.assertTrue((cfg.vault_dir / "00 Índice.md").exists())
            self.assertEqual(list(cfg.vault_root.glob(".dvinv-render-*")), [])
        finally:
            env.close()

    def test_redacao_quebrada_perde_so_a_etapa_sem_vazar(self):
        """Redação estruturada E passada da forma gravada quebradas: a etapa com segredo não é gravada (lacuna), o
        resto da extração é publicado e nenhum arquivo em disco tem o valor."""
        env = Env()
        try:
            cfg = env.cfg()
            orig_tree, orig_ser = snapshot_mod.secrets.redact_tree, snapshot_mod.secrets.redact_serialized
            snapshot_mod.secrets.redact_tree = lambda x: x  # redação "quebrada"
            snapshot_mod.secrets.redact_serialized = lambda x: (x, 0)
            try:
                def inject(p):  # nome de solução não é redigido na origem — só no redact_tree (desligado aqui)
                    if p.startswith("solutions"):
                        return [{"solutionid": G(11), "uniquename": "ContosoCore", "version": "1.0.0.0",
                                 "friendlyname": "Contoso https://x.contoso.example/?api_key=FAKEapikey0001",
                                 "ismanaged": False, "publisherid": {"customizationprefix": "contoso"}}]
                with patched_route(inject):
                    ctx, m, out = env.extract(cfg)
            finally:
                snapshot_mod.secrets.redact_tree, snapshot_mod.secrets.redact_serialized = orig_tree, orig_ser
            self.assertEqual(m["collectors"]["solutions"]["status"], "falhou", out)
            self.assertFalse(any("FAKEapikey0001" in t for _, t in all_text_under(cfg.raw_dir)))
            self.assertEqual(list(cfg.raw_dir.glob(".staging-*")), [])
        finally:
            env.close()

    def test_arquivo_fora_do_write_json_e_limpo_ou_removido(self):
        """Fonte decompilada com segredo: redigida no lugar e publicada; se não der para limpar, sai do snapshot como
        lacuna. A extração nunca é descartada por um arquivo."""
        from unittest import mock
        env = Env()
        try:
            for limpa in (True, False):
                stg = snapshot_mod.Staging(env.tmp / "raw")
                (stg.dir / "decompiled").mkdir()
                (stg.dir / "decompiled" / "x.cs").write_text('var u = "https://h/?api_key=FAKEapikey0001";')
                if limpa:
                    final, man = stg.publish({"tool": "dvinv"})
                    self.assertIn(secrets.REDACTED, (final / "decompiled" / "x.cs").read_text())
                else:
                    with mock.patch.object(secrets, "sanitize_file", lambda p: False):
                        final, man = stg.publish({"tool": "dvinv"})
                    self.assertFalse((final / "decompiled" / "x.cs").exists())
                    self.assertIn("removido", " ".join(g["what"] for g in man["gaps"]))
                self.assertFalse(any("FAKEapikey0001" in t for _, t in all_text_under(final)))
                self.assertTrue(snapshot_mod.verify(final)[0])
        finally:
            env.close()

# ================================================================================================
class TestSegredoSoNaFormaGravada(unittest.TestCase):
    """Strings vizinhas no JSON gravado (`"Authorization",\n "Content-Type"`) casavam o padrão de header e a
    varredura final descartava a extração inteira. Agora: redigido ao gravar; se sobrar, perde só a etapa."""

    def setUp(self):
        self.env = Env()

    def tearDown(self):
        self.env.close()

    def _with_headers(self, fn):
        import dvinv.collectors as cols

        def wrapped(ctx):
            fn(ctx)
            ctx.data["webresources"][0]["headers"] = ["Accept", "Authorization", "Content-Type"]
        i = next(k for k, (n, _f) in enumerate(cols.REGISTRY) if n == "webresources")
        orig = cols.REGISTRY[i]
        cols.REGISTRY[i] = ("webresources", wrapped)
        self.addCleanup(cols.REGISTRY.__setitem__, i, orig)

    def test_write_json_redige_vizinhos(self):
        stg = snapshot_mod.Staging(self.env.tmp / "raw")
        n = stg.write_json("x", {"h": ["Authorization", "Content-Type"], "ok": "texto"})
        text = (stg.dir / "x.json").read_text()
        self.assertGreaterEqual(n, 1)
        self.assertEqual(secrets.scan(text), [])
        self.assertEqual(json.loads(text)["ok"], "texto")

    def test_extracao_publica_com_vizinhos_redigidos(self):
        import dvinv.collectors as cols
        self._with_headers(dict(cols.REGISTRY)["webresources"])
        ctx, m, out = self.env.extract(self.env.cfg())
        self.assertEqual(m["collectors"]["webresources"]["status"], "ok", out)
        self.assertTrue(ctx.snapshot_dir.exists())
        self.assertIn("foram redigidos", out)

    def test_sobra_de_segredo_perde_so_a_etapa(self):
        import dvinv.collectors as cols
        from unittest import mock
        self._with_headers(dict(cols.REGISTRY)["webresources"])
        with mock.patch.object(secrets, "redact_serialized", lambda o: (o, 0)):
            ctx, m, out = self.env.extract(self.env.cfg())
        self.assertEqual(m["collectors"]["webresources"]["status"], "falhou", out)
        self.assertFalse((ctx.snapshot_dir / "webresources.json").exists())
        self.assertEqual(m["collectors"]["tables"]["status"], "ok")  # o resto da extração foi publicado
        self.assertIn("extração segue", out)


class TestMudancasEntreExtracoes(unittest.TestCase):
    """Semana seguinte: a nota de mudanças mostra o que mudou e os achados resolvidos, sem rodar diff."""

    def test_nota_de_mudancas(self):
        import copy
        env = Env()
        try:
            cfg = env.cfg()
            env.extract(cfg)
            env.render(cfg)
            nota = cfg.vault_dir / "Mudanças desde a extração anterior.md"
            self.assertIn("Primeira extração", nota.read_text())

            rota = tp.route  # a original: dentro do patch, tp.route é o próprio wrapper

            def corrige(path):  # o time pôs filtro de colunas no step de Update (resolve o PLG-01)
                if path.startswith("sdkmessageprocessingsteps?"):
                    steps = copy.deepcopy(rota(path))
                    for st in steps:
                        if st.get("sdkmessageprocessingstepid") == G(110):
                            st["filteringattributes"] = "contoso_tier"
                    return steps
                return None
            with patched_route(corrige):
                env.extract(cfg)
            v, out = env.render(cfg)
            texto = nota.read_text()
            self.assertIn("filtro de colunas", texto)
            self.assertRegex(texto, r"PLG-01[^\n]*resolvido")
            self.assertIn("Desde a extração anterior", (cfg.vault_dir / "00 Índice.md").read_text())
            csv_txt = (cfg.vault_dir / "Mudanças.csv").read_text(encoding="utf-8-sig")
            self.assertIn("Plugin steps;alterado;", csv_txt)
            self.assertIn("Achado;corrigido;PLG-01;", csv_txt)
            # sem mudança no ambiente: nova extração não acusa nada (ignora contagens e origem do conteúdo)
            with patched_route(corrige):
                env.extract(cfg)
            env.render(cfg)
            self.assertIn("Nenhuma mudança", nota.read_text())
            # etapa que falha numa das extrações: seus achados não viram "resolvidos"

            def falha(path):
                if path.startswith("sdkmessageprocessingsteps?"):
                    raise DataverseError(503, path, "indisponível")
                return None
            with patched_route(falha):
                env.extract(cfg)
            env.render(cfg)
            texto = nota.read_text()
            self.assertIn("Plugin steps", texto.split("Não comparados")[1].split("\n")[0])
            self.assertNotRegex(texto, r"PLG-0\d[^\n]*\| resolvido")
            self.assertRegex(texto, r"PLG-0\d[^\n]*não comparável")
        finally:
            env.close()


class TestMudancasNuncaDerrubaRender(unittest.TestCase):
    def test_snapshot_anterior_inesperado(self):
        from unittest import mock
        from dvinv import changes
        env = Env()
        try:
            cfg = env.cfg()
            env.extract(cfg)
            env.extract(cfg)
            with mock.patch.object(changes, "_compare", side_effect=KeyError("logical")):
                env.render(cfg)
            nota = (cfg.vault_dir / "Mudan\u00e7as desde a extra\u00e7\u00e3o anterior.md").read_text()
            self.assertIn("n\u00e3o p\u00f4de ser lida", nota)
            self.assertTrue((cfg.vault_dir / "00 \u00cdndice.md").exists())
        finally:
            env.close()


class TestP003UsoDeCampos(unittest.TestCase):
    def setUp(self):
        self.env = Env()

    def tearDown(self):
        self.env.close()

    def test_amostra_parcial_nunca_e_candidato(self):
        cfg = self.env.cfg()
        cfg.field_usage_max_records = 2   # fake pagina de 2 em 2: lê só a 1ª página

        def late_fill(p):  # nulo nos primeiros registros, preenchido depois; leitura de existência sem resposta
            if "$filter=_contoso_accountid_value ne null" in p:
                raise DataverseError(0, p, "tempo limite após 60s")
            if p.startswith("contoso_projects?$select="):
                return [{"contoso_projectid": G(500 + i), "contoso_name": f"P{i}",
                         "_contoso_accountid_value": G(1) if i >= 3 else None} for i in range(6)]
        with patched_route(late_fill):
            ctx, m, _ = self.env.extract(cfg)
        fu = fu_fields(ctx.snapshot_dir)
        tab = next(t for t in json.loads((ctx.snapshot_dir / "field_usage.json").read_text())
                   if t["table"] == "contoso_project")
        self.assertTrue(tab["method"].startswith("parcial"), tab["method"])
        self.assertFalse(tab["count_complete"])
        f = fu["contoso_project"]["contoso_accountid"]
        self.assertEqual(f["populated"], 0)
        self.assertEqual(f["bucket"], "inconclusivo")
        self.assertTrue(any("amostra" in r for r in f["inconclusive_reasons"]), f["inconclusive_reasons"])
        self.assertFalse(any(x["bucket"] == "candidato-seguro" for x in fu["contoso_project"].values()))
        v, _ = self.env.render(cfg)
        fnd = {x["id"]: x for x in json.loads((v.derived_dir / "findings.json").read_text())}
        self.assertIn("FLD-04", fnd)
        self.assertTrue(any("contoso_project.contoso_accountid" in e for e in fnd["FLD-04"]["evidence"]))
        self.assertFalse(any("contoso_accountid" in e for e in fnd.get("FLD-01", {}).get("evidence", [])))

    def _amostra_com_existencia(self, existe):
        """Amostra parcial com zero em contoso_accountid; a leitura de existência responde `existe`."""
        cfg = self.env.cfg()
        cfg.field_usage_max_records = 2
        probes = []

        def route(p):
            if "$filter=_contoso_accountid_value ne null" in p:
                probes.append(p)
                return [{"contoso_projectid": G(505)}] if existe else []
            if p.startswith("contoso_projects?$select="):
                return [{"contoso_projectid": G(500 + i), "contoso_name": f"P{i}",
                         "_contoso_accountid_value": G(1) if i >= 3 else None} for i in range(6)]
        with patched_route(route):
            ctx, m, _ = self.env.extract(cfg)
        self.assertEqual(len(probes), 1, "uma leitura de existência por coluna com zero na amostra")
        self.assertIn("$top=1", probes[0])
        tab = next(t for t in json.loads((ctx.snapshot_dir / "field_usage.json").read_text())
                   if t["table"] == "contoso_project")
        self.assertIn("+ existência em", tab["method"])
        return fu_fields(ctx.snapshot_dir)["contoso_project"]["contoso_accountid"]

    def test_amostra_parcial_com_valor_fora_da_amostra_e_uso(self):
        f = self._amostra_com_existencia(True)
        self.assertTrue(f["found_beyond_sample"])
        self.assertIn(f["bucket"], ("em-uso", "dados-sem-uso-conhecido"))

    def test_amostra_parcial_sem_valor_na_tabela_e_zero_exato(self):
        f = self._amostra_com_existencia(False)
        self.assertTrue(f["zero_confirmed"])
        self.assertEqual(f["populated"], 0)
        self.assertFalse(any("amostra" in r for r in f["inconclusive_reasons"]), f["inconclusive_reasons"])
        self.assertNotIn(f["bucket"], ("inconclusivo", "em-uso", "dados-sem-uso-conhecido"))

    def test_tabela_virtual_vazia_e_ilegivel_sem_cascata_de_chamadas(self):
        cfg = self.env.cfg()
        calls = []

        def route(p):
            if p.startswith("contoso_projects?"):
                calls.append(p)  # plugin quebrado no RetrieveMultiple: toda leitura da tabela falha
                raise DataverseError(400, p, '{"error":{"message":"Object reference not set to an instance of an object."}}')
            if p.startswith("accounts?$select=accountid&$top=1"):
                return []
        with patched_route(route):
            ctx, m, _ = self.env.extract(cfg)
        fu = {t["table"]: t for t in json.loads((ctx.snapshot_dir / "field_usage.json").read_text())}
        self.assertEqual(len([p for p in calls if p == "contoso_projects?$select=contoso_projectid&$top=1"]), 1)
        self.assertFalse([p for p in calls if "fetchXml" in p or "$filter" in p or p.startswith("contoso_projects?$select=contoso_projectid,")],
                         "nada além da sondagem")
        self.assertEqual(fu["contoso_project"]["method"], "falhou")
        self.assertEqual(fu["account"]["method"], "tabela vazia")
        self.assertTrue(fu["account"]["count_complete"])
        self.assertTrue(all(f["populated"] == 0 for f in fu["account"]["fields"]))
        self.assertEqual(fu["contoso_virtual"]["method"], "virtual")
        self.assertFalse(fu["contoso_virtual"]["count_complete"])
        self.assertFalse([q for q in m["queries"] if q["path"].startswith("contoso_virtuals?")])
        self.assertTrue(any(g["collector"] == "field_usage" and "virtual" in g["what"] and g["kind"] == "limitação"
                            for g in m["gaps"]))

    def test_forms_falhando_vira_inconclusivo(self):
        cfg = self.env.cfg()

        def fail_forms(p):
            if p.startswith("systemforms"):
                raise DataverseError(503, p, "indisponível")
        with patched_route(fail_forms):
            ctx, m, _ = self.env.extract(cfg)
        self.assertEqual(m["collectors"]["forms"]["status"], "falhou")
        fu = fu_fields(ctx.snapshot_dir)
        f = fu["account"]["contoso_legacy"]
        self.assertEqual(f["bucket"], "inconclusivo")
        self.assertIn("forms: falhou", f["inconclusive_reasons"])
        self.assertEqual(m["stats"]["field_usage"]["safe_candidates"], 0)
        v, _ = self.env.render(cfg)
        fnd = {x["id"] for x in json.loads((v.derived_dir / "findings.json").read_text())}
        self.assertNotIn("FLD-01", fnd)
        self.assertIn("FLD-04", fnd)
        note = (cfg.vault_dir / "Tabelas" / "account.md").read_text()
        self.assertIn("Cobertura incompleta", note)

    def test_sem_repositorio_e_inconclusivo(self):
        env = Env(repos=False)
        try:
            ctx, m, _ = env.extract(env.cfg())
            f = fu_fields(ctx.snapshot_dir)["account"]["contoso_legacy"]
            self.assertEqual(f["bucket"], "inconclusivo")
            self.assertTrue(any(r.startswith("repos:") for r in f["inconclusive_reasons"]))
        finally:
            env.close()

    def test_formulario_inativo_e_uso_fraco(self):
        cfg = self.env.cfg()
        inactive_xml = ('<form><tabs><tab><columns><column><sections><section><rows><row>'
                        '<cell><control id="l" datafieldname="contoso_legacy"/></cell></row></rows></section>'
                        '</sections></column></columns></tab></tabs></form>')

        def forms(p):
            if p.startswith(f"systemforms({G(62)})"):
                return {"formxml": inactive_xml}
            if p.startswith("systemforms?$select=formid,name") and "$filter" not in p:
                return [{"formid": G(60), "name": "Conta Principal", "type": 2, "objecttypecode": "account",
                         "formactivationstate": 1, "ismanaged": False},
                        {"formid": G(62), "name": "Conta Antiga", "type": 2, "objecttypecode": "account",
                         "formactivationstate": 0, "ismanaged": False}]
        with patched_route(forms):
            ctx, m, _ = self.env.extract(cfg)
        f = fu_fields(ctx.snapshot_dir)["account"]["contoso_legacy"]
        self.assertEqual(f["forms_inactive"], ["Conta Antiga"])
        self.assertEqual(f["forms"], [])
        self.assertEqual(f["bucket"], "sem-dados-uso-fraco")
        v, _ = self.env.render(cfg)
        fnd = {x["id"]: x for x in json.loads((v.derived_dir / "findings.json").read_text())}
        self.assertTrue(any("contoso_legacy" in e and "Conta Antiga" in e for e in fnd["FLD-02"]["evidence"]))
        self.assertFalse(any("contoso_legacy" in e for e in fnd.get("FLD-01", {}).get("evidence", [])))

    def test_candidato_so_com_cobertura_completa_e_texto_de_investigacao(self):
        cfg = self.env.cfg()
        ctx, m, _ = self.env.extract(cfg)
        tab = next(t for t in json.loads((ctx.snapshot_dir / "field_usage.json").read_text()) if t["table"] == "account")
        self.assertTrue(tab["coverage_complete"] and tab["count_complete"], tab.get("missing_sources"))
        self.assertEqual(fu_fields(ctx.snapshot_dir)["account"]["contoso_legacy"]["bucket"], "candidato-seguro")
        label = usage_mod.BUCKETS["candidato-seguro"].lower()
        self.assertIn("investigação de remoção", label)
        self.assertIn("confirmar integrações externas", label)
        v, _ = self.env.render(cfg)
        fnd = {x["id"]: x for x in json.loads((v.derived_dir / "findings.json").read_text())}
        self.assertIn("investigação de remoção", fnd["FLD-01"]["title"])
        self.assertNotRegex(fnd["FLD-01"]["title"] + fnd["FLD-01"]["detail"], r"(?i)seguro (a|para) remo")
        sec = (cfg.vault_dir / "05 Uso de Campos.md").read_text()
        self.assertIn("Candidatos a investigação de remoção", sec)
        self.assertNotIn("Candidatos seguros", sec)


# ================================================================================================
class _Resp:
    def __init__(self, body):
        self.status, self._body = 200, json.dumps(body).encode()

    def read(self):
        return self._body

    def getheader(self, name, default=None):
        return default


class _Conn:
    def __init__(self, pages):
        self.pages, self.requests = list(pages), []

    def request(self, method, target, headers=None):
        self.requests.append((method, target, headers))

    def getresponse(self):
        return _Resp(self.pages.pop(0))

    def close(self):
        pass


class _Cred:
    def __init__(self):
        self.calls = 0

    def get_token(self, *scopes, **_):
        self.calls += 1
        return type("T", (), {"token": "tok-fake", "expires_on": 4_000_000_000})()


class TestP102NextLink(unittest.TestCase):
    def setUp(self):
        self.cfg = type("C", (), {"url": "https://contoso.crm.dynamics.com", "parallel": 1,
                                  "api": "https://contoso.crm.dynamics.com/api/data/v9.2"})()

    def client(self, pages):
        cred = _Cred()
        c = Client(self.cfg, cred)
        conn = _Conn(pages)
        c._conn = lambda host, fresh=False: conn
        return c, cred, conn

    def test_nextlink_para_outro_host_e_recusado(self):
        for evil in ("https://evil.example/api/data/v9.2/accounts?$skiptoken=1",
                     "http://contoso.crm.dynamics.com/api/data/v9.2/accounts?$skiptoken=1",
                     "https://contoso.crm.dynamics.com.evil.example/x",
                     "https://user:pw@contoso.crm.dynamics.com/api/data/v9.2/accounts",
                     "https://contoso.crm.dynamics.com:8443/api/data/v9.2/accounts"):
            c, cred, conn = self.client([{"value": [{"a": 1}], "@odata.nextLink": evil}])
            with self.assertRaises(UnsafeUrlError, msg=evil):
                c.get_all("accounts?$select=name")
            self.assertEqual(len(conn.requests), 1, f"seguiu nextLink {evil}")

    def test_token_nao_sai_para_host_desconhecido(self):
        c, cred, conn = self.client([])
        with self.assertRaises(UnsafeUrlError):
            c._request("https://evil.example/api/data/v9.2/WhoAmI()")
        with self.assertRaises(UnsafeUrlError):
            c.get("https://evil.example/api/data/v9.2/WhoAmI()")
        self.assertEqual(cred.calls, 0)
        self.assertEqual(conn.requests, [])

    def test_mesmo_host_segue_normalmente(self):
        nxt = "https://CONTOSO.crm.dynamics.com/api/data/v9.2/accounts?$select=name&$skiptoken=2"
        c, cred, conn = self.client([{"value": [{"a": 1}], "@odata.nextLink": nxt}, {"value": [{"a": 2}]}])
        self.assertEqual(c.get_all("accounts?$select=name"), [{"a": 1}, {"a": 2}])
        self.assertEqual(len(conn.requests), 2)

    def test_paginacao_do_uso_de_campos_valida_nextlink(self):
        env = Env()
        try:
            cfg = env.cfg()
            client = tp.FakeClient(cfg, credential=None)

            def evil_page(url, page_size=5000):
                return {"value": [{"contoso_projectid": G(1), "contoso_name": None}],
                        "@odata.nextLink": "https://evil.example/next"}
            client._request = evil_page
            ctx = Context(cfg, client, Scope(cfg))
            t = {"entityset": "contoso_projects", "primary_id": "contoso_projectid", "logical": "contoso_project"}
            with self.assertRaises(UnsafeUrlError):
                usage_mod._page_counts(ctx, t, [{"logical": "contoso_name", "type": "String"}])
        finally:
            env.close()


class TestP103CacheDeToken(unittest.TestCase):
    def test_sem_cache_por_padrao_e_nunca_texto_puro(self):
        calls = []

        def opts(**kw):
            calls.append(kw)
            return kw
        kw = auth_mod.devicecode_kwargs(None, None, False, opts)
        self.assertNotIn("cache_persistence_options", kw)
        kw = auth_mod.devicecode_kwargs("t", None, True, opts)
        self.assertEqual(calls, [{"name": "dvinv", "allow_unencrypted_storage": False}])
        src = Path(auth_mod.__file__).read_text()
        self.assertNotIn("allow_unencrypted_storage=True", src)


# ================================================================================================
class TestPerfilMetadataOnly(unittest.TestCase):
    def test_perfil_trava_deep_mesmo_com_deep_all(self):
        env = Env(extra={"profile": "metadata_only", "deep": {"field_usage": True, "webresource_content": True}})
        try:
            cfg = env.cfg()
            for k in config_mod.PROFILES["metadata_only"]:
                self.assertFalse(cfg.deep[k], k)
            self.assertTrue(cfg.deep["record_counts"], "record_counts (contagem agregada) fica permitido")
            self.assertEqual(cfg.profile, "metadata_only")
            ctx, m, _ = env.extract(cfg)
            self.assertEqual(m["profile"], "metadata_only")
            self.assertEqual(sorted(m["profile_blocked"]), sorted(config_mod.PROFILES["metadata_only"]))
            paths = [q["path"] for q in m["queries"]]
            for bad in ("$select=content", "clientdata", "xaml", "plugintracelogs?", "annotations", "audits", "&$orderby=createdon desc",
                        "teammemberships", "fetchXml", "systemuserrolescollection", "systemusers?$select=systemuserid,fullname"):
                self.assertFalse([p for p in paths if bad in p], f"perfil metadata_only leu {bad}")
            self.assertFalse((ctx.snapshot_dir / "field_usage.json").exists())
            self.assertFalse((ctx.snapshot_dir / "users.json").exists(), "lista nominal de usuários no metadata_only")
            self.assertTrue((ctx.snapshot_dir / "pcf.json").exists(), "PCF (metadado de customização) fica permitido")
            env.render(cfg)
            amb = (cfg.vault_dir / "01 Ambiente.md").read_text()
            self.assertIn("| Perfil de coleta | metadata_only |", amb)
        finally:
            env.close()

    def test_cli_sobrepoe_yaml(self):
        env = Env()
        try:
            cfg = config_mod.load(env.tmp / "inventory.yaml", {"deep_all": True, "profile": "metadata_only"})
            self.assertFalse(cfg.deep["webresource_content"] or cfg.deep["field_usage"] or cfg.deep["storage"])
            with self.assertRaises(SystemExit):
                config_mod.load(env.tmp / "inventory.yaml", {"profile": "inexistente"})
        finally:
            env.close()


class TestWindows(unittest.TestCase):
    """Comportamentos que só aparecem no Windows, simulados (validação real: scripts/validar-windows.ps1)."""

    def test_troca_da_pasta_em_uso_tenta_de_novo_e_explica(self):
        from unittest import mock
        from dvinv.render import obsidian
        calls = []

        def busy(src, dst):
            calls.append(1)
            if len(calls) < 3:
                raise PermissionError(32, "arquivo em uso")
        with mock.patch.object(obsidian.os, "rename", busy), mock.patch("time.sleep"):
            obsidian._rename_retry("a", "b")
        self.assertEqual(len(calls), 3)
        with mock.patch.object(obsidian.os, "rename", side_effect=PermissionError(5, "negado")), mock.patch("time.sleep"):
            with self.assertRaises(SystemExit) as ctx:
                obsidian._rename_retry("a", "b")
        self.assertIn("pasta em uso", str(ctx.exception))

    def test_vault_grava_sempre_lf(self):
        import tempfile
        from pathlib import Path as P
        from dvinv.render.obsidian import Vault
        d = P(tempfile.mkdtemp())
        v = Vault(d, "Dataverse/X", "X")
        v.write("Dataverse/X/n", {"tipo": "t"}, "linha1\r\nlinha2\r\n")
        v.write("Dataverse/X/c.csv", None, "a;b\r\n1;2\r\n", raw=True)
        for f in (d / "Dataverse/X/n.md", d / "Dataverse/X/c.csv"):
            self.assertNotIn(b"\r", f.read_bytes(), f)

    def test_nome_da_nota_cabe_em_260_caracteres(self):
        """Pasta longa no Windows + step com nome longo: o caminho absoluto passava de 259 e o render parava com
        FileNotFoundError no meio. O nome da nota encurta para caber."""
        from dvinv.render.obsidian import Vault, WIN_MAX_PATH, TITLE_MAX
        root_len = len(r"C:\Contoso\Compartilhado\inventario\dataverse-compartilhado\vault") + 1 + 24
        step = ("Contoso.Plugins.Vendas.Pedido.ValidarLimiteDeCreditoDoClienteAntesDeAprovar: "
                "Update of contoso_pedidodevenda (Pre-operation, sincrono, filtrado)")
        self.assertGreater(len(step), TITLE_MAX)
        v = Vault(Path(tempfile.mkdtemp()), "VendasContosoCompleto", "X")
        v.limit_paths(root_len)
        for i in range(3):  # nomes iguais depois de encurtar ganham " (n)" e continuam cabendo
            v.reserve("step", f"id{i}", "Plugin Steps", step)
        rels = [v.paths[("step", f"id{i}")] for i in range(3)]
        self.assertEqual(len(set(rels)), 3)
        for rel in rels:
            self.assertLessEqual(root_len + 1 + len(rel) + len(".md"), WIN_MAX_PATH, rel)
        self.assertTrue(rels[0].startswith("VendasContosoCompleto/Plugin Steps/Contoso.Plugins.Vendas"))
        # sem limite (Linux/macOS), o nome continua como antes
        livre = Vault(Path(tempfile.mkdtemp()), "VendasContosoCompleto", "X")
        livre.reserve("step", "id0", "Plugin Steps", step)
        self.assertEqual(len(livre.paths[("step", "id0")].rsplit("/", 1)[-1]), TITLE_MAX)
        # raiz tão longa que o nome perderia sentido: para antes de escrever, explicando o que fazer
        with self.assertRaises(SystemExit) as ctx:
            Vault(Path(tempfile.mkdtemp()), "VendasContosoCompleto", "X").limit_paths(200)
        self.assertIn("subst", str(ctx.exception))


class TestLogDeExecucao(unittest.TestCase):
    def test_tee_grava_com_hora_e_repassa(self):
        import io as _io
        from dvinv.cli import _Tee
        out, fh = _io.StringIO(), _io.StringIO()
        t = _Tee(out, fh)
        t.write("[dvinv] tables ...\n[dvinv]   colunas")
        t.write(" 10/20\n")
        self.assertEqual(out.getvalue(), "[dvinv] tables ...\n[dvinv]   colunas 10/20\n")
        linhas = fh.getvalue().splitlines()
        self.assertEqual(len(linhas), 2)
        self.assertRegex(linhas[0], r"^\d\d:\d\d:\d\d \[dvinv\] tables")
        self.assertRegex(linhas[1], r"^\d\d:\d\d:\d\d \[dvinv\]   colunas 10/20$")


class TestRegrasDasLacunas(unittest.TestCase):
    """Regras que vieram das lacunas priorizadas em references/boas-praticas.md."""

    @staticmethod
    def step(i, **kw):
        s = {"id": f"s{i}", "name": f"step {i}", "handler_kind": "plugintype", "type": "Contoso.Plugins.AccountPre",
             "message": "Update", "entity": "account", "stage": "PreOperation", "mode": "Síncrono",
             "enabled": True, "filtering": "name"}
        s.update(kw)
        return s

    @staticmethod
    def ids(d):
        return {f["id"]: f for f in findings_mod.compute(d)}

    def test_plugins(self):
        st = [self.step(1), self.step(2, filtering="NAME "),  # duplicado (mesmo filtering, outra grafia)
              self.step(3, filtering="telephone1"),            # outro filtering: não é duplicado
              self.step(4, message="RetrieveMultiple", entity="annotation", filtering=None),
              self.step(5, stage="PostOperation (legado)", message="Create", filtering=None),
              self.step(6, enabled=False)]
        asms = [{"id": "a1", "name": "Contoso.Plugins", "solutions": ["ContosoCore", "ContosoHotfix"]},
                {"id": "a2", "name": "Contoso.Outro", "solutions": ["ContosoCore", "Default"]}]
        f = self.ids({"plugins": {"steps": st, "assemblies": asms}})
        self.assertEqual(f["PLG-05"]["metric"], 1)
        self.assertEqual({r[1] for r in f["PLG-05"]["refs"]}, {"s1", "s2"})
        self.assertEqual(f["PLG-06"]["metric"], 2)
        self.assertEqual(f["PLG-07"]["evidence"], ["Contoso.Plugins: ContosoCore, ContosoHotfix"])

    def test_js_no_codigo(self):
        code = {"a.js": "Xrm.Page.ui.refreshRibbon(); window.top.location; window.open('x'); console.log(1);",
                "b.js": "var x = '/_static/_common/scripts/jquery-2.1.1.min.js'; Xrm.Navigation.openAlertDialog({});",
                "c.js": "formContext.ui.refreshRibbon ; // sem chamada\nfunction alertar(){}"}
        wrs = [{"id": n, "name": n, "content": c, "js": {"third_party": False}} for n, c in code.items()]
        f = self.ids({"webresources": wrs})
        for fid in ("JS-07", "JS-08", "JS-09", "JS-10"):
            self.assertEqual(f[fid]["evidence"], ["a.js"], fid)
        self.assertEqual(f["JS-11"]["evidence"], ["b.js"])

    def test_flows(self):
        from dvinv.collectors.processes import parse_flow

        def flow(params, conditions=None, connectors=("commondataserviceforapps",)):
            trig = {"type": "OpenApiConnectionWebhook", "inputs": {"host": {"operationId": "SubscribeWebhookTrigger"},
                                                                    "parameters": params}}
            if conditions:
                trig["conditions"] = conditions
            cd = {"properties": {"definition": {"triggers": {"t": trig}, "actions": {}},
                                 "connectionReferences": {c: {"api": {"name": "shared_" + c}} for c in connectors}}}
            return parse_flow(json.dumps(cd))

        sem = flow({"subscriptionRequest/message": 3})
        self.assertEqual(sem["dv_trigger"], {"message": 3, "filter": False})
        com = flow({"subscriptionRequest/message": 4, "subscriptionRequest/filteringattributes": "name"})
        cond = flow({"subscriptionRequest/message": 3}, conditions=[{"expression": "@x"}])
        criar = flow({"subscriptionRequest/message": 1})
        legado = flow({"subscriptionRequest/message": 1}, connectors=("commondataservice",))
        procs = [dict(p, id=n, name=n, category="Cloud Flow", active=True, entity="account", managed=True)
                 for n, p in (("sem", sem), ("com", com), ("cond", cond), ("criar", criar), ("legado", legado))]
        f = self.ids({"processes": procs})
        self.assertEqual(f["FLW-02"]["evidence"], ["account: sem"])
        self.assertEqual(f["FLW-03"]["evidence"], ["legado"])

    def test_patch_e_comparabilidade(self):
        f = self.ids({"solution_history": [{"solution": "ContosoCore_Patch", "patch": True},
                                           {"solution": "ContosoCore", "patch": False}]})
        self.assertEqual(f["ALM-08"]["evidence"], ["ContosoCore_Patch"])
        from dvinv import changes
        novo = {"processes": [{"id": "1", "dv_trigger": None}]}
        antigo = {"processes": [{"id": "1"}]}  # extração de versão do kit que não gravava o gatilho
        self.assertTrue(changes._has_field(novo, *changes.FINDING_FIELDS_BY_ID["FLW-02"]))
        self.assertFalse(changes._has_field(antigo, *changes.FINDING_FIELDS_BY_ID["FLW-02"]))


class TestPromptsNoVault(unittest.TestCase):
    """O render grava os prompts do kit em .github/prompts/ sem tocar nos arquivos do time."""

    def setUp(self):
        from dvinv.render import agents
        self.agents = agents
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        env = self.tmp / "Dataverse" / "HML"
        env.mkdir(parents=True)
        (env / "AGENT-INDEX.md").write_text("---\nambiente: HML\nurl: https://contoso.crm.dynamics.com\n---\n# x\n")
        self.d = self.tmp / ".github" / "prompts"

    def test_grava_prompts_catalogo_e_cita_no_agents(self):
        self.agents.update_root(self.tmp, repo=True)
        nomes = sorted(p.name for p in self.d.iterdir())
        self.assertIn("impacto-evolutiva.prompt.md", nomes)
        self.assertIn("boas-praticas.md", nomes)
        self.assertNotIn("_modelo.prompt.md", nomes)
        txt = (self.d / "impacto-evolutiva.prompt.md").read_text()
        self.assertTrue(txt.startswith("---\nname: impacto-evolutiva\n"), "frontmatter na primeira linha (Copilot)")
        self.assertIn("<!-- dvinv:prompt impacto-evolutiva.prompt.md ", txt)
        agt = (self.tmp / "AGENTS.md").read_text()
        self.assertIn("`/impacto-evolutiva`", agt)
        self.assertLessEqual(len(agt.split(self.agents.BEGIN)[1].splitlines()), 30)
        self.assertIn(".github/prompts/", (self.tmp / "README.md").read_text())

    def test_idempotente(self):
        self.agents.update_root(self.tmp)
        p = self.d / "diagnostico-erro.prompt.md"
        antes = p.stat().st_mtime_ns
        self.agents.update_root(self.tmp)
        self.assertEqual(p.stat().st_mtime_ns, antes, "sem mudança no kit, o arquivo não é regravado")

    def test_arquivos_do_time_ficam(self):
        self.d.mkdir(parents=True)
        (self.d / "impacto-evolutiva.prompt.md").write_text("# versão do time\n")
        self.agents.update_root(self.tmp)
        kit = (self.d / "diagnostico-erro.prompt.md").read_text()
        (self.d / "diagnostico-nosso.prompt.md").write_text(kit + "\nAjuste do time.\n")  # cópia com outro nome
        (self.d / "antigo.prompt.md").write_text("---\nname: antigo\n---\n<!-- dvinv:prompt antigo.prompt.md — x -->\n")
        w = self.agents.update_root(self.tmp)
        self.assertEqual((self.d / "impacto-evolutiva.prompt.md").read_text(), "# versão do time\n")
        self.assertTrue(any("impacto-evolutiva.prompt.md" in x and "não sobrescrito" in x for x in w), w)
        self.assertIn("Ajuste do time.", (self.d / "diagnostico-nosso.prompt.md").read_text())
        self.assertFalse((self.d / "antigo.prompt.md").exists(), "prompt que saiu do kit é removido")

    def test_sem_agent_index_ainda_grava_e_comando_prompts(self):
        (self.tmp / "Dataverse" / "HML" / "AGENT-INDEX.md").unlink()
        self.agents.update_root(self.tmp)
        self.assertTrue((self.d / "impacto-evolutiva.prompt.md").exists(), "prompts não dependem do AGENT-INDEX")
        from dvinv import cli
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(cli.main(["prompts", "--vault", str(self.tmp)]), 0)
        self.assertIn("prompts do Copilot: 5 em", out.getvalue())
        self.assertIn("skill em uso:", out.getvalue())

    def test_avisa_quando_a_skill_nao_tem_prompts(self):
        orig = self.agents.KIT_DIR
        self.agents.KIT_DIR = self.tmp / "skill-antiga"
        try:
            w = self.agents.update_root(self.tmp)
        finally:
            self.agents.KIT_DIR = orig
        self.assertTrue(any("prompts do kit não encontrados" in x for x in w), w)


class TestUsoEResiduos(unittest.TestCase):
    """Atividade das tabelas, formulários fora de apps e candidatos a limpeza (preparação de migração)."""

    @staticmethod
    def base(**kw):
        d = {"manifest": {"extracted_at": "2026-10-22T10:00:00Z"},
             "tables": [{"logical": "contoso_old", "id": "t1", "custom": True, "record_count": 500},
                        {"logical": "contoso_live", "id": "t2", "custom": True, "record_count": 10},
                        {"logical": "contoso_empty", "id": "t3", "custom": True, "record_count": 0},
                        {"logical": "account", "id": "t4", "custom": False, "record_count": 9000}],
             "table_activity": {"inactive_days": 365, "tables": {
                 "contoso_old": {"last_created": "2024-01-10", "last_modified": "2025-06-30"},
                 "contoso_live": {"last_created": "2026-10-01"},
                 "account": {"last_modified": "2019-01-01"}}}}  # nativa: nunca vira resíduo
        d.update(kw)
        return d

    def test_atividade_usa_a_data_da_extracao_e_so_tabela_custom(self):
        from dvinv import residuos
        d = self.base()
        self.assertEqual([(t["logical"], last) for t, last in residuos.stale_tables(d)], [("contoso_old", "2025-06-30")])
        d["table_activity"]["inactive_days"] = 600  # 2025-06-30 fica dentro da janela
        self.assertEqual(residuos.stale_tables(d), [])
        d = self.base(manifest={})  # sem data de referência: não conclui
        self.assertEqual(residuos.stale_tables(d), [])
        f = {x["id"]: x for x in findings_mod.compute(self.base())}
        self.assertEqual(f["TAB-01"]["evidence"], ["contoso_old: 500 registros · última atividade 2025-06-30"])
        self.assertEqual(f["TAB-02"]["evidence"], ["contoso_empty"])

    def test_formulario_por_app_respeita_selecao_de_formularios(self):
        from dvinv import residuos
        forms = [{"id": "F1", "name": "Principal", "entity": "contoso_live", "type_code": 2, "active": True},
                 {"id": "F2", "name": "Antigo", "entity": "contoso_live", "type_code": 2, "active": True},
                 {"id": "F3", "name": "Old", "entity": "contoso_old", "type_code": 2, "active": True},
                 {"id": "F4", "name": "Desativado", "entity": "contoso_old", "type_code": 7, "active": False},
                 {"id": "F5", "name": "Painel", "entity": "contoso_old", "type_code": 0, "active": True}]
        apps = {"modeldriven": [], "availability": [
            {"id": "a1", "name": "Vendas", "tables": ["t2"], "forms": ["f1"]},  # escolhe só F1 em contoso_live
            {"id": "a2", "name": "Backoffice", "tables": ["t1"], "forms": []}]}  # todos os forms de contoso_old
        d = self.base(forms=forms, apps=apps)
        fa = residuos.form_apps(d)
        self.assertEqual(fa["f1"], ["Vendas"])
        self.assertEqual(fa["f2"], [])
        self.assertEqual(fa["f3"], ["Backoffice"])
        self.assertNotIn("f5", fa, "painel não é formulário de registro")
        f = {x["id"]: x for x in findings_mod.compute(d)}
        self.assertEqual(f["FRM-01"]["evidence"], ["contoso_live / Antigo"])
        self.assertEqual(f["FRM-02"]["evidence"], ["contoso_old / Desativado"])
        d.pop("apps")  # disponibilidade não coletada (snapshot antigo): sem FRM-01, FRM-02 continua
        f = {x["id"]: x for x in findings_mod.compute(d)}
        self.assertNotIn("FRM-01", f)
        self.assertIn("FRM-02", f)

    def test_candidatos_em_ondas_e_situacao(self):
        from dvinv import dependencies as deps_mod, residuos
        g = deps_mod.Graph()
        tbl, form = g.node("table", "contoso_old"), g.node("form", "F4", "contoso_old / Desativado", sub="contoso_old")
        view = g.node("view", "V1", "contoso_old / Todos", sub="contoso_old")
        flow = g.node("process", "P1", "Sync antigo", sub="flow")
        g.edge(form, tbl, "formulário de")                  # candidato que usa candidato → onda anterior
        g.edge(view, tbl, "view de", source="plataforma")    # não candidato registrado pela plataforma → bloqueia
        wr = g.node("webresource", "contoso_/js/x.js")
        g.edge(flow, wr, "chama")                           # referência inferida → revisar
        forms = [{"id": "F4", "name": "Desativado", "entity": "contoso_old", "type_code": 7, "active": False}]
        fnd = [{"id": "UI-03", "refs": [("webresource", "contoso_/js/x.js")]}]
        rows = {r["key"]: r for r in residuos.candidates(self.base(forms=forms), g, fnd)}
        self.assertEqual(rows["form:F4"]["wave"], 1)
        self.assertEqual(rows["table:contoso_old"]["wave"], 2)
        self.assertEqual(rows["table:contoso_old"]["status"], "bloqueado pela plataforma")
        self.assertEqual(rows["table:contoso_old"]["hard"], ["contoso_old / Todos (view, view de)"])
        self.assertEqual(rows["webresource:contoso_/js/x.js"]["status"], "revisar referências")
        self.assertEqual(rows["table:contoso_empty"]["status"], "sem dependente no inventário")
        fu = [{"table": "contoso_live", "fields": [{"logical": "contoso_x", "bucket": "sem-dados-na-ui",
                                                    "forms": ["Principal"], "views": []}]}]
        rows = {r["key"]: r for r in residuos.candidates(self.base(field_usage=fu), deps_mod.Graph(), [])}
        self.assertEqual(rows["column:contoso_live.contoso_x"]["status"], "ajustar formulário/view antes")

    def test_gatilhos_por_campo(self):
        from dvinv.collectors.processes import parse_flow
        from dvinv.render import campos

        def flow(params):
            trig = {"type": "OpenApiConnectionWebhook", "inputs": {"host": {"operationId": "SubscribeWebhookTrigger"},
                                                                    "parameters": params}}
            return parse_flow(json.dumps({"properties": {"definition": {"triggers": {"t": trig}, "actions": {}}}}))

        com = flow({"subscriptionRequest/message": 3, "subscriptionRequest/entityname": "account",
                    "subscriptionRequest/filteringattributes": "contoso_tier, Name"})
        self.assertEqual((com["trigger_table"], com["trigger_fields"]), ("account", ["contoso_tier", "name"]))
        sem = flow({"subscriptionRequest/message": 4, "subscriptionRequest/entityname": "account"})
        criar = flow({"subscriptionRequest/message": 1, "subscriptionRequest/entityname": "account"})
        procs = [dict(com, id="f1", name="Flow filtrado", category="Cloud Flow", active=True),
                 dict(sem, id="f2", name="Flow sem filtro", category="Cloud Flow", active=True),
                 dict(criar, id="f3", name="Flow de criação", category="Cloud Flow", active=True),
                 {"id": "w1", "name": "WF tier", "category": "Workflow", "active": True, "entity": "account",
                  "on_update": "contoso_tier"},
                 {"id": "b1", "name": "Regra tier", "category": "Business Rule", "active": True, "entity": "account",
                  "field_refs": ["contoso_tier"]},
                 {"id": "w2", "name": "WF desligado", "category": "Workflow", "active": False, "entity": "account",
                  "on_update": "contoso_tier"}]
        steps = [{"id": "s1", "name": "Step filtrado", "message": "Update", "entity": "account", "enabled": True,
                  "filtering": "contoso_tier"},
                 {"id": "s2", "name": "Step sem filtro", "message": "Update", "entity": "account", "enabled": True},
                 {"id": "s3", "name": "Step de Create", "message": "Create", "entity": "account", "enabled": True}]
        forms = [{"id": "F1", "name": "Principal", "entity": "account", "active": True,
                  "handlers": [{"event": "onchange", "field": "contoso_tier", "function": "Contoso.onTier"},
                               {"event": "onload", "field": None, "function": "Contoso.onLoad"}]}]
        per, any_change = campos.triggers({"processes": procs, "plugins": {"steps": steps}, "forms": forms})
        tier = per[("account", "contoso_tier")]
        self.assertEqual(tier["t_plugins"], {"Step filtrado"})
        self.assertEqual(tier["t_workflows"], {"WF tier"})
        self.assertEqual(tier["t_flows"], {"Flow filtrado"})
        self.assertEqual(tier["t_onchange"], {"Principal: Contoso.onTier"})
        self.assertEqual(tier["t_rules"], {"Regra tier"})
        self.assertEqual(per[("account", "name")]["t_flows"], {"Flow filtrado"})
        self.assertEqual(any_change["account"], {"plugins": {"Step sem filtro"}, "flows": {"Flow sem filtro"}})

    def test_campo_nativo_no_xaml_so_pela_referencia_estruturada(self):
        from dvinv.collectors.processes import XAML_FIELD_RE
        xaml = ('<mxswa:GetEntityProperty Attribute="estimatedvalue" Entity="[x]" EntityName="opportunity" />'
                '<mcwb:StepDefinition DataFieldName="StatusCode" /><x:String>name description</x:String>')
        self.assertEqual(sorted(a.lower() for a in XAML_FIELD_RE.findall(xaml)), ["estimatedvalue", "statuscode"])

    def test_ultima_atividade_sem_batch_com_tempo_curto_e_parada_por_falhas_seguidas(self):
        env = Env(repos=False)
        self.addCleanup(env.close)
        cfg = env.cfg()
        cli = tp.FakeClient(cfg, credential=None)
        cli._bearer = lambda: "fake"
        quick_seen, calls = [], []

        def cortada(url, page_size=5000, quick=None):  # proxy/VPN cortando toda consulta de ordenação
            calls.append(url)
            quick_seen.append(quick)
            raise DataverseError(0, url, "RemoteDisconnected após 30s")
        cli._request = cortada
        tables = [{"logical": f"contoso_t{i}", "entityset": f"contoso_t{i}s", "record_count": 10,
                   "columns": [{"logical": "createdon"}, {"logical": "modifiedon"}]} for i in range(10)]
        tables.append({"logical": "contoso_grande", "entityset": "contoso_grandes", "record_count": 9_000_000,
                       "columns": [{"logical": "createdon"}]})
        ctx = Context(cfg, cli, Scope(cfg))
        ctx.data["tables"] = tables
        antes = tp.FakeClient.batches
        with contextlib.redirect_stdout(io.StringIO()):
            usage_mod.collect_table_activity(ctx)
        self.assertEqual(tp.FakeClient.batches, antes, "sem $batch")
        self.assertTrue(quick_seen and all(q == usage_mod.ACTIVITY_TIMEOUT for q in quick_seen), quick_seen)
        self.assertLessEqual(len(calls), usage_mod.ACTIVITY_BREAKER + usage_mod.ACTIVITY_WORKERS,
                             "depois das falhas seguidas a etapa para de consultar")
        self.assertFalse(any("contoso_grandes" in u for u in calls), "tabela acima do teto não é consultada")
        gaps = " ".join(g["what"] for g in ctx.gaps)
        self.assertIn("etapa interrompida", gaps)
        self.assertIn("acima de 5.000.000 registros", gaps)
        self.assertEqual(ctx.data["table_activity"]["tables"], {})

    def test_comparabilidade_com_snapshot_antigo(self):
        from dvinv import changes
        self.assertTrue(changes._has_field({"apps": {"availability": []}}, *changes.FINDING_FIELDS_BY_ID["FRM-01"]))
        self.assertFalse(changes._has_field({"apps": {"modeldriven": []}}, *changes.FINDING_FIELDS_BY_ID["FRM-01"]))


class TestCamadasDeSolucao(unittest.TestCase):
    """Extra camadas: todos os tipos gerenciados do escopo, propriedades alteradas por camada, ALM-07/ALM-09."""

    @staticmethod
    def ch(*kv):
        return json.dumps({"Attributes": [{"Key": k, "Value": v} for k, v in kv]})

    def route(self, path):
        import urllib.parse
        p = urllib.parse.unquote(path.split("&__page=")[0])
        m = re.search(r"msdyn_componentid eq '([^']+)' and msdyn_solutioncomponentname eq '(\w+)'", p)
        if not m:
            return tp.route(path)
        self.asked.append((m.group(2), m.group(1)))
        rows = self.layers(m.group(1), p)
        if "msdyn_changes" in p:
            self.assertIn("msdyn_solutionname eq 'Active'", p, "alterações só da camada Active")
        return [r for r in rows if "eq 'Active'" not in p or r["msdyn_solutionname"] == "Active"]  # o serviço respeita `eq`

    def layers(self, oid, p):
        if oid == "f1":  # formulário: Active que só mudou data/versão → ALM-09
            return [{"msdyn_order": 1, "msdyn_solutionname": "System", "msdyn_changes": self.ch(("formxml", "<form/>"))},
                    {"msdyn_order": 2, "msdyn_solutionname": "Active",
                     "msdyn_changes": self.ch(("modifiedon", "2026-10-01"), ("versionnumber", 7))}]
        if oid == "v1":  # view: Active mexeu no fetchxml (só o nome vai) e na descrição (com segredo)
            return [{"msdyn_order": 1, "msdyn_solutionname": "ContosoCore", "msdyn_changes": self.ch(("name", "Ativos"))},
                    {"msdyn_order": 2, "msdyn_solutionname": "Active", "msdyn_changes": self.ch(
                        ("fetchxml", "<fetch>FAKEjson0011</fetch>"), ("description", SECRET_VECTORS["JSON apiKey"]))}]
        if oid == "r1":  # papel: duas soluções gerenciadas empilhadas, sem Active
            return [{"msdyn_order": 1, "msdyn_solutionname": "ContosoBase", "msdyn_publishername": "Contoso"},
                    {"msdyn_order": 2, "msdyn_solutionname": "ContosoVendas", "msdyn_publishername": "Contoso"}]
        if oid == "s1":
            raise DataverseError(500, p, '{"error":{"message":"falha simulada"}}')
        return [{"msdyn_order": 1, "msdyn_solutionname": "ContosoCore"}]

    def ctx(self, **deep):
        from unittest import mock
        env = Env(repos=False)
        self.addCleanup(env.close)
        cfg = env.cfg()
        cfg.deep.update({"solution_layers": True, **deep})
        cli = tp.FakeClient(cfg, credential=None)
        cli._bearer = lambda: "fake"
        self.asked = []
        patch = mock.patch.object(tp, "route", self.route)
        patch.start()
        self.addCleanup(patch.stop)
        ctx = Context(cfg, cli, Scope(cfg))
        ctx.data.update({
            "tables": [{"logical": "account", "id": "T1", "managed": True, "columns": [
                {"logical": "contoso_tier", "id": "c1", "custom": True, "managed": True},
                {"logical": "name", "id": "c2", "custom": False, "managed": True},
                {"logical": "contoso_new", "id": "c3", "custom": True, "managed": False}]},
                {"logical": "contoso_project", "id": "t2", "managed": False, "columns": []}],
            "forms": [{"id": "f1", "name": "Conta", "entity": "account", "managed": True},
                      {"id": "f2", "name": "Rascunho", "entity": "account", "managed": False}],
            "views": [{"id": "v1", "name": "Contas ativas", "entity": "account", "managed": True}],
            "security": {"roles": [{"id": "r1", "name": "Vendedor Contoso", "managed": True, "scope_reason": "solução"},
                                   {"id": "r9", "name": "Fora do escopo", "managed": True}]},
            "plugins": {"steps": [{"id": "s1", "name": "AccountPre", "entity": "account", "managed": True, "enabled": True}]},
        })
        return ctx

    def test_tipos_alteracoes_e_achados(self):
        from dvinv.collectors import customization
        ctx = self.ctx(solution_layers_columns=False)  # deep_all liga a opção
        with contextlib.redirect_stdout(io.StringIO()):
            customization.collect_solution_layers(ctx)
        tipos = list(dict.fromkeys(t for t, _ in self.asked))
        self.assertEqual(tipos, ["Entity", "SystemForm", "SavedQuery", "Role", "SdkMessageProcessingStep", "Attribute"])
        ids = {i for _, i in self.asked}
        self.assertTrue({"t1", "f1", "v1", "r1", "s1", "c1"} <= ids, ids)  # GUID em minúsculas
        self.assertFalse(ids & {"t2", "f2", "r9", "c2", "c3"}, "não gerenciado, fora do escopo ou coluna nativa")
        comps = {x["id"]: x for x in ctx.data["solution_layers"]["components"]}
        self.assertEqual(comps["f1"]["layers"][0]["changed"], [])
        self.assertNotIn("changed", comps["f1"]["layers"][1], "camada de base não lista 'alterações'")
        view_top = comps["v1"]["layers"][0]
        self.assertEqual(view_top["changed"], ["description", "fetchxml"])
        self.assertEqual(list(view_top["values"]), ["description"], "conteúdo (fetchxml) não vai para o vault")
        self.assertNotIn("FAKEjson0011", json.dumps(ctx.data["solution_layers"]))
        self.assertEqual(ctx.stats["solution_layers"]["failed"], 1)
        self.assertTrue(any("AccountPre" in g["what"] for g in ctx.gaps), ctx.gaps)
        st = ctx.stats["solution_layers"]
        self.assertEqual((st["active_on_top"], st["active_changed"], st["active_empty"]), (2, 1, 1), st)

        fnd = {f["id"]: f for f in findings_mod.compute(ctx.data)}
        self.assertEqual(fnd["ALM-07"]["evidence"], ["View account / Contas ativas: description, fetchxml"])
        self.assertEqual(fnd["ALM-07"]["refs"], [("table", "account")])
        self.assertEqual(fnd["ALM-09"]["evidence"], ["Formulário account / Conta"])
        bloco = obsidian.layers_block(comps["r1"])
        self.assertIn("| 2 | ContosoVendas | Contoso | — | — |", bloco)
        self.assertIn("| 1 | ContosoBase | Contoso | — | (base) |", bloco)
        # 2ª passada só nos componentes com Active por cima: formulário e view (o papel não tem Active)
        self.assertEqual(sorted(i for t, i in self.asked if (t, i) != ("Role", "r1")).count("f1"), 2)
        self.assertEqual(sum(1 for _, i in self.asked if i == "r1"), 1)

    def test_teto_colunas_nativas_e_formato_antigo(self):
        from dvinv import changes
        from dvinv.collectors import customization
        ctx = self.ctx(solution_layers_max=3, solution_layers_columns=True)
        with contextlib.redirect_stdout(io.StringIO()):
            customization.collect_solution_layers(ctx)
        self.assertEqual(ctx.stats["solution_layers"]["scope"], 7, "com a opção, a coluna nativa entra")
        self.assertEqual(ctx.stats["solution_layers"]["queried"], 3)
        gap = next(g for g in ctx.gaps if g["kind"] == "limitação")
        self.assertEqual(gap["error"], "ficaram de fora componentes de: Role, SdkMessageProcessingStep, Attribute")
        self.assertEqual(list(dict.fromkeys(t for t, _ in self.asked)), ["Entity", "SystemForm", "SavedQuery"])
        # snapshot até a 0.6: {tabela: camadas} — continua gerando o achado, mas não é comparado com o formato novo
        old = {"solution_layers": {"account": [{"order": 2, "solution": "Active"}, {"order": 1, "solution": "System"}]}}
        f_old = {f["id"]: f for f in findings_mod.compute(old)}
        self.assertEqual(f_old["ALM-07"]["evidence"], ["Tabela account"])
        need = changes.FINDING_FIELDS_BY_ID["ALM-07"]
        self.assertFalse(changes._has_field(old, *need))
        self.assertTrue(changes._has_field(ctx.data, *need))



class TestFederacao(unittest.TestCase):
    """Vários vaults lidos juntos: mesma chave, nome igual com chave diferente, soluções e onde-existe."""

    DEP_H = ["Origem", "Origem id", "Origem tipo", "Origem nome", "Relação", "Fonte", "Destino", "Destino id",
             "Destino tipo", "Destino nome", "Nota origem", "Nota destino", "Origem no escopo", "Destino no escopo"]
    COMP_H = ["Chave", "Tipo", "Código do tipo", "Nome", "Pai", "Id", "No escopo", "Só em soluções gerenciadas",
              "Soluções", "Nota"]

    def unidade(self, nome, amb, deps, comps, solucoes, run_id):
        import csv as csv_mod
        env = self.tmp / nome / "Dataverse" / amb
        (env / "Soluções").mkdir(parents=True)
        for fname, header, rows in (("Dependências.csv", self.DEP_H, deps), ("Componentes.csv", self.COMP_H, comps)):
            with open(env / fname, "w", encoding="utf-8-sig", newline="") as fh:
                csv_mod.writer(fh, delimiter=";", lineterminator="\n").writerows([header] + rows)
        for uniq, ver, managed in solucoes:
            (env / "Soluções" / f"{uniq}.md").write_text(
                f"---\ntipo: solucao\nnome: {uniq}\nversao: {ver}\ngerenciada: {str(managed).lower()}\n"
                "publisher: Contoso\n---\n# x\n", encoding="utf-8")
        (env / "AGENT-INDEX.md").write_text(f"---\ntipo: indice-agente\nsnapshot: {run_id}\n---\n# x\n", encoding="utf-8")
        return env

    def setUp(self):
        from dvinv import federacao
        self.fed = federacao
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        js_a = ["webresource:contoso_/js/base.js", G(1), "webresource", "contoso_/js/base.js"]
        js_b = ["webresource:contoso_/js/base.js", G(1), "webresource", "contoso_/js/base.js"]
        tab = ["table:account", G(2), "table", "account"]
        # unidade A: base.js (mesmo GUID em B), flow "Sincronizar cliente" com GUID próprio, solução 1.0
        self.a = self.unidade("unidadeA", "PRD", [
            js_a + ["web resource em formulário", "plataforma"] + tab
            + ["Dataverse/PRD/WebResources/base.md", "Dataverse/PRD/Tabelas/account.md", "sim", "sim"],
            [G(10), G(10), "flow", "Sincronizar cliente", "usa", "kit", "table:account", G(2), "table", "account",
             "Dataverse/PRD/Processos/sync.md", "Dataverse/PRD/Tabelas/account.md", "sim", "sim"],
        ], [["webresource:contoso_/js/base.js", "Web Resource", "61", "contoso_/js/base.js", "", G(1), "sim", "",
             "ContosoBase", "Dataverse/PRD/WebResources/base.md"],
            ["ponta-so-no-catalogo", "Web Resource", "61", "contoso_/js/so_a.js", "", G(3), "sim", "", "ContosoA",
             "Dataverse/PRD/WebResources/so_a.md"]],
            [("ContosoBase", "1.0.0.0", True), ("ContosoA", "2.0.0.0", False)], "20261015T120000Z")
        # unidade B: base.js igual, mesmo flow com outro GUID, solução base em 1.1
        self.b = self.unidade("unidadeB", "HML", [
            js_b + ["web resource em formulário", "plataforma"] + tab
            + ["Dataverse/HML/WebResources/base.md", "Dataverse/HML/Tabelas/account.md", "sim", "sim"],
            [G(20), G(20), "flow", "Sincronizar cliente", "usa", "kit", "table:account", G(2), "table", "account",
             "Dataverse/HML/Processos/sync.md", "Dataverse/HML/Tabelas/account.md", "sim", "sim"],
        ], [], [("ContosoBase", "1.1.0.0", True)], "20261020T080000Z")

    def test_mesmo_vault_duas_vezes_e_recusado(self):
        """Revisão do PR #3: a mesma pasta com dois rótulos contava cada componente como presente em duas unidades."""
        for specs in ([f"A={self.a}", f"B={self.a}"], [str(self.tmp / "unidadeA"), f"B={self.a}"],
                      [f"A={self.a}", f"B={self.a / '..' / 'PRD'}"]):
            with self.assertRaises(SystemExit) as cm:
                self.fed.fontes(specs)
            self.assertIn("o mesmo vault entrou mais de uma vez", str(cm.exception))
        self.assertEqual(len(self.fed.fontes([f"A={self.a}", f"B={self.b}"])), 2)

    def test_federa_chave_nome_e_solucao(self):
        fs = self.fed.fontes([str(self.tmp / "unidadeA"), f"B={self.b}"])
        self.assertEqual([(f.label, f.extracao) for f in fs], [("unidadeA/PRD", "2026-10-15"), ("B", "2026-10-20")])
        r = self.fed.federate(fs)
        comp = {row[0]: row for row in r["componentes"]}
        self.assertEqual(comp["webresource:contoso_/js/base.js"][3:6], [2, "unidadeA/PRD; B", "sim"])
        self.assertIn("unidadeA/PRD: ContosoBase", comp["webresource:contoso_/js/base.js"][6])
        self.assertIn("table:account", comp)
        self.assertNotIn(G(10), comp, "GUID diferente não é a mesma chave")
        self.assertNotIn("ponta-so-no-catalogo", comp, "só numa unidade")
        nomes = {row[1]: row for row in r["nomes"]}
        self.assertEqual(nomes["Sincronizar cliente"][2:], [2, f"unidadeA/PRD: {G(10)} | B: {G(20)}"])
        sol = {row[0]: row for row in r["solucoes"]}
        self.assertEqual(sol["ContosoBase"][1], 2)
        self.assertEqual(sol["ContosoBase"][4], "sim", "versões diferentes")
        self.assertEqual(sol["ContosoA"][1:3], [1, "unidadeA/PRD"])

    def test_grava_deterministico_e_onde_existe(self):
        fs = self.fed.fontes([f"A={self.a}", f"B={self.b}"])
        out = self.tmp / "Federação"
        self.fed.write(fs, out)
        antes = {n: (out / n).read_bytes() for n in self.fed.FILES}
        self.fed.write(self.fed.fontes([f"A={self.a}", f"B={self.b}"]), out)
        self.assertEqual(antes, {n: (out / n).read_bytes() for n in self.fed.FILES}, "saída determinística")
        nota = antes["00 Federação.md"].decode()
        self.assertIn("não reúso aprovado", nota)
        self.assertNotIn(b"\r\n", antes["Componentes federados.csv"])
        oe = self.fed.cmd_onde_existe(fs, "so_a.js")
        self.assertIn("com resultado: A · sem resultado: B", oe)
        with self.assertRaises(SystemExit):
            self.fed.fontes([f"A={self.a}", f"A={self.b}"])
        from dvinv import cli as cli_mod
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            cli_mod.main(["onde-existe", "Sincronizar cliente", "--vault", f"A={self.a}", "--vault", f"B={self.b}"])
        self.assertIn("com resultado: A, B", buf.getvalue())
        with self.assertRaises(SystemExit):
            cli_mod.main(["buscar", "x", "--vault", str(self.a), "--vault", str(self.b)])

class TestOrigemPeloPublisher(unittest.TestCase):
    """Origem pelo publisher (scope.origem): só sai do escopo o que o catálogo PROVA ser da Microsoft ou de publisher
    excluído. Customização do cliente — gerenciada ou não, com ou sem prefixo — nunca se perde (DEV, HML e PRD)."""

    SOLS = [  # soluções visíveis
        {"id": G(10), "uniquename": "Default", "managed": False, "publisher": "Default Publisher"},
        {"id": G(11), "uniquename": "ContosoCore", "managed": True, "publisher": "Contoso", "publisher_prefix": "contoso",
         "in_scope": True},
        {"id": G(12), "uniquename": "ContosoFluxos", "managed": True, "publisher": "Contoso Squad", "publisher_prefix": "cs"},
        {"id": G(13), "uniquename": "SalesApp", "managed": True, "publisher": "Microsoft Dynamics 365",
         "publisher_prefix": "msdynce"},
        {"id": G(14), "uniquename": "CreatorKit", "managed": True, "publisher": "Power CAT", "publisher_prefix": "cat"},
        {"id": G(15), "uniquename": "Active", "managed": False, "publisher": "Default Publisher"},
    ]
    HIDDEN = [{"id": G(16), "uniquename": "msdyn_AppInterno", "managed": True, "publisher": "Contoso Interno?"},
              {"id": G(13), "uniquename": "SalesApp", "managed": True, "publisher": "Microsoft Dynamics 365"}]

    def scope(self, members, names=None, **cfg_kw):
        kw = dict(name="T", url="https://contoso.crm.dynamics.com", prefixes=["contoso_"], keywords=["contoso"],
                  scope_all=True, exclude_publishers=["Power CAT"])
        kw.update(cfg_kw)
        sc = Scope(config_mod.Config(**kw))
        data = {"solutions": self.SOLS, "_solutions_hidden": self.HIDDEN,
                "catalog": {"members": [[ct, oid, sid, 0] for ct, oid, sid in members], "names": names or {}}}
        self.assertTrue(sc.load_catalog(data))
        return sc

    def test_customizacao_nunca_se_perde(self):
        sc = self.scope([(29, G(100), G(12)), (29, G(100), G(10)),   # gerenciado, sem prefixo, solução do cliente
                         (61, G(101), G(10)),                          # gerenciado só na Default: sem prova → fica
                         (61, G(102), G(13)), (61, G(102), G(15)),     # da Microsoft, mas customizado (Active) → fica
                         (61, G(103), G(14)), (61, G(103), G(11))])    # Power CAT + solução do cliente → fica
        self.assertEqual(sc.reason("Aprovar pedido", True, G(100), by_origin=True), "all")
        self.assertEqual(sc.origin(G(100), "Aprovar pedido", True), "cliente")
        self.assertEqual(sc.reason("Legado/x.js", True, G(101), by_origin=True), "all")
        self.assertEqual(sc.origin(G(101), "Legado/x.js", True), "indeterminada")
        self.assertIn("legado/x.js", sc.kept_undetermined)
        self.assertEqual(sc.reason("Sales/x.js", True, G(102), by_origin=True), "all")
        self.assertEqual(sc.reason("cat_x.js", True, G(103), by_origin=True), "solution")
        self.assertEqual(sc.reason("Sem catalogo", False, G(999), by_origin=True), "unmanaged")  # DEV: não gerenciado
        self.assertEqual(sc.origin(G(999), "contoso_novo.js", True), "cliente")                 # prefixo do escopo

    def test_microsoft_e_publisher_excluido_saem(self):
        sc = self.scope([(61, G(110), G(13)), (61, G(110), G(10)),   # só em solução da Microsoft (visível)
                         (61, G(111), G(16)),                          # só em solução oculta
                         (29, G(112), G(14)),                          # só Power CAT
                         (29, G(113), G(14)), (29, G(113), G(13))])    # Power CAT + Microsoft
        self.assertIsNone(sc.reason("Sales/ClientCommon.js", True, G(110), by_origin=True))
        self.assertIsNone(sc.reason("AppCommon/x.js", True, G(111), by_origin=True))
        self.assertIsNone(sc.reason("Rubric AI Grading Flow", True, G(112), by_origin=True))
        self.assertEqual(sc.origin(G(113), "x", True), "excluido")
        self.assertEqual(sc.origin_summary(), {"solução da Microsoft": 2, "publisher excluído": 1})
        # sem by_origin (ex. papéis) ou só "excluido" (tabelas): o nativo da Microsoft continua
        self.assertEqual(sc.reason("Sales/ClientCommon.js", True, G(110)), "all")
        self.assertEqual(sc.reason("account", True, G(110), by_origin="excluido"), "all")
        self.assertIsNone(sc.reason("cat_tabela", True, G(112), by_origin="excluido"))

    def test_recurso_cc_herda_a_origem_do_controle_pcf(self):
        names = {G(120): [66, "contoso_Contoso.TierPicker", None], G(121): [66, "MscrmControls.Grid.ReadOnlyGrid", None]}
        sc = self.scope([(66, G(120), G(12)), (66, G(121), G(16))], names)
        # PCF do cliente também gera cc_…: o prefixo sozinho não decide
        self.assertEqual(sc.reason("cc_Contoso.TierPicker/bundle.js", True, G(130), keyword_match=False,
                                   by_origin=True), "all")
        self.assertEqual(sc.origin(G(130), "cc_Contoso.TierPicker/bundle.js", True), "cliente")
        self.assertIsNone(sc.reason("cc_MscrmControls.Grid.ReadOnlyGrid/strings/x.1046.resx", True, G(131), by_origin=True))
        self.assertEqual(sc.origin_summary(), {"recurso de controle PCF da Microsoft": 1})
        self.assertEqual(sc.origin(G(132), "cc_Desconhecido.X/bundle.js", True), "indeterminada")  # sem controle: fica

    def test_solucao_do_publisher_do_escopo_sem_scope_all(self):
        # antes: com all: false, processo gerenciado sem prefixo no nome em solução do publisher do cliente sumia
        sc = self.scope([(29, G(140), G(11))], scope_all=False)
        self.assertEqual(sc.reason("Aprovar pedido (squad)", True, G(140), by_origin=True), "solution")
        self.assertEqual(sc.solutions_of(G(140)), ["ContosoCore"])

    def test_sem_catalogo_vale_a_regra_por_nome(self):
        sc = Scope(config_mod.Config(name="T", url="https://x", prefixes=["contoso_"], scope_all=True))
        self.assertFalse(sc.load_catalog({"solutions": self.SOLS}))
        self.assertIsNone(sc.origin(G(110), "Sales/ClientCommon.js", True))
        self.assertEqual(sc.reason("Sales/ClientCommon.js", True, G(110), by_origin=True), "all")
        self.assertEqual(sc.origin_summary(), {})
        off = Scope(config_mod.Config(name="T", url="https://x", scope_all=True, origin=False))
        self.assertFalse(off.load_catalog({"catalog": {"members": [[61, G(110), G(13), 0]]}, "solutions": self.SOLS}))

    def test_palavra_chave_no_inicio_de_um_trecho(self):
        from dvinv.scope import keyword_hit
        self.assertTrue(keyword_hit("contoso", "contoso - aprovar pedido"))
        self.assertTrue(keyword_hit("contoso", "[pa] contoso_x"))
        self.assertTrue(keyword_hit("contoso", "contosovendas.plugins"))
        self.assertFalse(keyword_hit("ion", "autonomous_case_operation"))  # antes: "ion" casava todo "-tion"
        self.assertFalse(keyword_hit("sd", "msdynaib_answermatch"))      # antes: "sd" casava todo "msdyn"
        sc = Scope(config_mod.Config(name="T", url="https://x", keywords=["ion", "contoso"]))
        self.assertIsNone(sc.reason("Configuration Action", True, None))
        self.assertEqual(sc.reason("ION - Atualizar cliente", True, None), "keyword")

    def test_ribbon_ignora_botao_que_so_chama_js_nativo(self):
        from types import SimpleNamespace
        from dvinv.collectors import ui
        xml = ('<RibbonDefinitions><Button Id="Mscrm.Form.account.Delete" Command="Mscrm.DeletePrimaryRecord"/>'
               '<Button Id="Mscrm.Form.account.Assign" Command="Mscrm.AssignPrimaryRecord"/>'
               '<Button Id="contoso.Sync" Command="contoso.cmd.Sync"/>'
               '<CommandDefinition Id="Mscrm.DeletePrimaryRecord"><Actions><JavaScriptFunction '
               'Library="$webresource:Main_system_library.js" FunctionName="XrmCore.Commands.Delete"/></Actions></CommandDefinition>'
               '<CommandDefinition Id="Mscrm.AssignPrimaryRecord"><Actions><JavaScriptFunction '
               'Library="$webresource:contoso_/js/assign.js" FunctionName="assign"/></Actions></CommandDefinition>'
               '<CommandDefinition Id="contoso.cmd.Sync"><Actions><JavaScriptFunction '
               'Library="$webresource:contoso_/js/erp.js" FunctionName="sync"/></Actions></CommandDefinition>'
               '</RibbonDefinitions>')
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("RibbonXml.xml", xml)
        import base64
        payload = {"CompressedEntityXml": base64.b64encode(buf.getvalue()).decode()}
        client = SimpleNamespace(get_batch=lambda ents, path, **kw: [(e, payload, None) for e in ents])
        cfg = config_mod.Config(name="T", url="https://x", prefixes=["contoso_"], scope_all=True)
        sc = Scope(cfg)
        sc.tables = {"account"}
        ctx = SimpleNamespace(client=client, scope=sc, cfg=cfg, stats={}, gap=lambda *a, **k: None,
                              data={"webresources": [{"name": "contoso_/js/assign.js"}],  # Main_system_library: fora
                                    "_webresource_names": ["main_system_library.js", "contoso_/js/assign.js"]})
        ui.collect_ribbons(ctx)
        got = {b["button"] for b in ctx.data["ribbons"]}
        # nativo que chama JS do cliente fica (é customização); referência quebrada do cliente fica (vale o nome)
        self.assertEqual(got, {"Mscrm.Form.account.Assign", "contoso.Sync"})
        self.assertEqual(ctx.stats["ribbons"]["native_buttons_skipped"], 1)


class TestContratoDeProcessos(unittest.TestCase):
    """Entrada e saída de cloud flows e Actions clássicas (para quem chama: integração, teste de carga)."""

    def flow(self, trig, actions=None):
        from dvinv.collectors.processes import parse_flow
        return parse_flow(json.dumps({"properties": {"definition": {"triggers": {"gatilho": trig},
                                                                       "actions": actions or {}}}}))["contract"]

    def test_http_com_esquema_e_respostas_aninhadas(self):
        trig = {"type": "Request", "kind": "Http", "inputs": {"method": "POST", "relativePath": "clientes/{id}", "schema": {
            "type": "object", "required": ["documento"],
            "properties": {"documento": {"type": "string", "title": "CPF ou CNPJ"},
                           "data": {"type": "string", "format": "date-time"},
                           "itens": {"type": "array", "items": {"type": "integer"}}, "livre": {}}}}}
        ok = {"type": "Response", "kind": "Http", "inputs": {"statusCode": 200, "body": "@body('x')", "schema": {
            "type": "object", "properties": {"nome": {"type": "string"}, "score": {"type": "number"}}}}}
        erro = {"type": "Response", "kind": "Http", "inputs": {"statusCode": 400,
                                                                "body": {"erro": "@{outputs('y')}", "nome": "x"}}}
        c = self.flow(trig, {"Cond": {"type": "If", "actions": {"Ok": ok}, "else": {"actions": {"Erro_cliente": erro}}}})
        self.assertEqual(c["chamada"], "HTTP POST /clientes/{id}")
        self.assertEqual(c["entrada"], [["documento", "String", True, "CPF ou CNPJ"], ["data", "String (date-time)", False, ""],
                                        ["itens", "Array de Integer", False, ""], ["livre", "?", False, ""]])
        # saída = só a resposta de sucesso; a de erro fica separada, com os próprios campos
        self.assertEqual(c["saida"], [["nome", "String", ""], ["score", "Number", ""]])
        self.assertEqual(c["sucesso"], ["Ok"])
        self.assertEqual(c["respostas"], [["Ok", "Http", "200", [["nome", "String", ""], ["score", "Number", ""]]],
                                          ["Erro cliente", "Http", "400", [["erro", "?", "chave do corpo"],
                                                                           ["nome", "?", "chave do corpo"]]]])
        self.assertNotIn("outputs('y')", json.dumps(c), "valores e expressões do corpo nunca são gravados")

    def test_tipos_anulaveis_e_respostas_de_sucesso_com_tipos_diferentes(self):
        """Revisão do PR #3: item de array com tipo em lista derrubava o parser (TypeError) e a saída misturava
        os campos das respostas 200 e 400, ficando com o primeiro tipo."""
        trig = {"type": "Request", "kind": "Http", "inputs": {"schema": {"type": "object", "required": "sim",
            "properties": {"ids": {"type": "array", "items": {"type": ["string", "null"]}},
                           "obs": {"type": ["null", "string"], "title": 7}, "qualquer": {"type": []},
                           "tupla": {"type": "array", "items": [{"type": "string"}]}}}}}
        r = lambda st, props: {"type": "Response", "inputs": {"statusCode": st, "schema": {  # noqa: E731
            "type": "object", "properties": props}}}
        acoes = {"Cond": {"type": "If", "actions": {"Ok_A": r(200, {"codigo": {"type": "integer"}})},
                          "else": {"actions": {"Ok_B": r(201, {"codigo": {"type": "string"}}),
                                               "Erro": r(400, {"codigo": {"type": "string"}, "erro": {"type": "string"}})}}},
                 "Fim": r("@variables('st')", {"extra": {"type": "boolean"}})}
        c = self.flow(trig, acoes)
        self.assertEqual(c["entrada"], [["ids", "Array de String (ou nulo)", False, ""],
                                        ["obs", "String (ou nulo)", False, "7"], ["qualquer", "?", False, ""],
                                        ["tupla", "Array", False, ""]])
        self.assertEqual(c["saida"], [["codigo", "Integer ou String", ""]])
        self.assertEqual(c["sucesso"], ["Ok A", "Ok B"])
        self.assertEqual(c["dinamicas"], ["Fim"], "status por expressão pode ser 200 ou 500: não entra na saída 2xx")
        self.assertEqual([x[:3] for x in c["respostas"] if x[0] == "Erro"], [["Erro", "Http", "400"]])

    def test_contrato_com_defeito_nao_derruba_a_analise_do_flow(self):
        from unittest import mock
        from dvinv.collectors import processes
        cd = {"properties": {"definition": {"triggers": {"manual": {"type": "Request", "kind": "Http"}},
                                            "actions": {"Chama": {"type": "Http", "inputs": {"uri": "https://erp.contoso.example/x"}}}},
                             "connectionReferences": {"sql": {"api": {"name": "shared_sql"}}}}}
        with mock.patch.object(processes, "flow_contract", side_effect=TypeError("quebrado")):
            info = processes.parse_flow(json.dumps(cd))
        self.assertNotIn("contract", info)
        self.assertEqual(info["contract_error"], "TypeError: quebrado")
        self.assertEqual((info["trigger"], info["connectors"], info["http_hosts"], info["actions"]),
                         ("Instantâneo", ["sql"], ["erp.contoso.example"], 1))

    def test_power_apps_v2_v1_dataverse_e_agendado(self):
        v2 = self.flow({"type": "Request", "kind": "PowerAppV2", "inputs": {"schema": {"type": "object", "required": ["text"],
                        "properties": {"text": {"type": "string", "title": "Conta"}, "boolean": {"type": "boolean",
                                                                                                  "title": "Ativo"}}}}},
                       {"Responder": {"type": "Response", "kind": "PowerApp", "inputs": {"statusCode": 200, "schema": {
                           "type": "object", "properties": {"resultado": {"type": "string", "title": "Resultado"}}}}}})
        self.assertEqual(v2["chamada"], "Power Apps (V2)")
        self.assertEqual(v2["entrada"][0], ["text", "String", True, "Conta"])
        self.assertEqual(v2["saida"], [["resultado", "String", "Resultado"]])
        from dvinv.collectors.processes import parse_flow
        cd = {"properties": {"definition": {"triggers": {"manual": {"type": "Request", "kind": "PowerApp"}}, "actions": {
            "A": {"type": "Compose", "inputs": "@triggerBody()['Compor_Entrada']"},
            "B": {"type": "Compose", "inputs": "@triggerBody()?['Atualizar_Id']"}}}}}
        v1 = parse_flow(json.dumps(cd))["contract"]
        self.assertEqual((v1["chamada"], v1["origem"]), ("Power Apps (v1)", "inferido"))
        self.assertEqual([e[0] for e in v1["entrada"]], ["Atualizar_Id", "Compor_Entrada"])
        dv = self.flow({"type": "OpenApiConnectionWebhook", "inputs": {"host": {"operationId": "SubscribeWebhookTrigger"},
                        "parameters": {"subscriptionRequest/message": 4, "subscriptionRequest/entityname": "account",
                                       "subscriptionRequest/filteringattributes": "Name, contoso_tier"}}})
        self.assertEqual(dv["chamada"], "Dataverse: Create ou Update de account, colunas de filtro: name, contoso_tier")
        ag = self.flow({"type": "Recurrence", "recurrence": {"frequency": "Hour", "interval": 2}})
        self.assertEqual((ag["chamada"], ag["entrada"], ag["saida"]), ("Agendado: a cada 2 Hour", [], []))

    def test_argumentos_da_action_classica(self):
        from dvinv.collectors.processes import xaml_arguments
        xaml = (
            '<Activity x:Class="XrmWorkflow"><x:Members>'
            '<x:Property Name="InputEntities" Type="InArgument(scg:IDictionary(x:String, mxs:Entity))" />'
            '<x:Property Name="CreatedEntities" Type="InArgument(scg:IDictionary(x:String, mxs:Entity))" />'
            '<x:Property Name="Documento" Type="InArgument(x:String)"><x:Property.Attributes>'
            '<mxswa:ArgumentRequiredAttribute Value="True" /><mxswa:ArgumentTargetAttribute Value="False" />'
            '<mxswa:ArgumentDescriptionAttribute Value="CPF do cliente" /><mxswa:ArgumentDirectionAttribute Value="Input" />'
            '<mxswa:ArgumentEntityAttribute Value="" /></x:Property.Attributes></x:Property>'
            '<x:Property Name="Target" Type="InArgument(mxs:EntityReference)"><x:Property.Attributes>'
            '<mxswa:ArgumentRequiredAttribute Value="True" /><mxswa:ArgumentTargetAttribute Value="True" />'
            '<mxswa:ArgumentDirectionAttribute Value="Input" /><mxswa:ArgumentEntityAttribute Value="account" />'
            '</x:Property.Attributes></x:Property>'
            '<x:Property Name="Limite" Type="InArgument(mxs:Money)"><x:Property.Attributes>'
            '<mxswa:ArgumentRequiredAttribute Value="False" /><mxswa:ArgumentDirectionAttribute Value="Input" />'
            '</x:Property.Attributes></x:Property>'
            '<x:Property Name="Resultado" Type="OutArgument(x:String)"><x:Property.Attributes>'
            '<mxswa:ArgumentRequiredAttribute Value="True" /><mxswa:ArgumentDirectionAttribute Value="Output" />'
            '</x:Property.Attributes></x:Property></x:Members></Activity>')
        ent, sai = xaml_arguments(xaml)
        self.assertEqual(ent, [["Documento", "String", True, "CPF do cliente"],
                               ["Target", "EntityReference (account)", True, "registro da ação vinculada"],
                               ["Limite", "Money", False, ""]])
        self.assertEqual(sai, [["Resultado", "String", ""]])
        self.assertEqual(xaml_arguments(None), ([], []))

    def test_secao_na_nota(self):
        from dvinv.render.obsidian import contract_block
        self.assertEqual(contract_block(None), [])
        md = "\n".join(contract_block({"chamada": "Action (POST)", "mensagem": "contoso_Buscar",
                                       "entrada": [["Documento", "String", True, "CPF|CNPJ"]],
                                       "saida": [], "respostas": [], "origem": "xaml"}))
        self.assertIn("## Contrato (entrada e saída)", md)
        self.assertIn("- Chamada: Action (POST)\n- Mensagem: `contoso_Buscar`", md)
        self.assertIn("| Documento | String | ✅ | CPF\\|CNPJ |", md)
        self.assertIn("### Saída\n\n_nenhum_", md)
        md = "\n".join(contract_block({"chamada": "Power Apps (v1)", "entrada": [], "saida": [["r", "?", ""]],
                                       "respostas": [["Responder", "PowerApp", "200", 1]], "origem": "inferido"}))
        self.assertIn("Entrada inferida das referências `triggerBody()`", md)
        self.assertIn("- Respostas: Responder (PowerApp 200, 1 campo(s))", md, "snapshot da versão anterior do kit")
        md = "\n".join(contract_block({"chamada": "HTTP POST", "entrada": [], "saida": [["id", "String", ""]],
                                       "sucesso": ["Ok"], "respostas": [["Ok", "Http", "200", [["id", "String", ""]]],
                                                                        ["Erro", "Http", "400", [["erro", "String", ""]]]]}))
        self.assertIn("- Respostas: Ok (Http 200, 1 campo(s)); Erro (Http 400, 1 campo(s))", md)
        self.assertIn("- Saída acima: resposta(s) 2xx Ok", md)
        self.assertIn("### Outras respostas (erro)\n\n| Resposta | Status | Nome | Tipo | Descrição |", md)
        self.assertIn("| Erro | 400 | erro | String | — |", md)
        self.assertNotIn("| Ok | 200 |", md)
        md = "\n".join(contract_block({"chamada": "HTTP POST", "entrada": [], "saida": [], "sucesso": [],
                                       "dinamicas": ["Responder"],
                                       "respostas": [["Responder", "Http", "@variables('st')", [["dados", "Object", ""]]]]}))
        self.assertIn("nenhuma resposta com status 2xx fixo", md)
        self.assertIn("### Respostas com status dinâmico\n\n| Resposta | Status | Nome | Tipo | Descrição |", md)
        self.assertIn("| Responder | @variables('st') | dados | Object | — |", md)
        self.assertNotIn("Outras respostas (erro)", md)
        # snapshot do PR #4 (status por expressão como sucesso): o render reclassifica sem recoletar
        antigo = {"chamada": "HTTP POST", "entrada": [], "saida": [["dados", "Object", ""], ["id", "String", ""]],
                  "sucesso": ["Ok", "Dinamica"], "respostas": [["Ok", "Http", "200", [["id", "String", ""]]],
                                                               ["Dinamica", "Http", "@x", [["dados", "Object", ""]]]]}
        md = "\n".join(contract_block(antigo))
        self.assertIn("### Saída\n\n| Nome | Tipo | Descrição |\n|---|---|---|\n| id | String | — |\n\n", md)
        self.assertIn("- Saída acima: resposta(s) 2xx Ok\n", md)
        self.assertIn("| Dinamica | @x | dados | Object | — |", md)
        self.assertEqual(antigo["sucesso"], ["Ok", "Dinamica"], "o dicionário do snapshot não é alterado")


class TestPublicacaoConjunta(unittest.TestCase):
    """Revisão do PR #3: vault e derivados publicados juntos — os dois novos ou os dois anteriores."""

    def setUp(self):
        self.env = Env()
        self.addCleanup(self.env.close)
        self.cfg = self.env.cfg()
        self.env.extract(self.cfg)
        self.env.render(self.cfg)
        self.indice = self.cfg.vault_dir / "00 Índice.md"
        # no corpo gerado (o que fica abaixo do marcador manual é preservado de propósito)
        self.indice.write_text(self.indice.read_text(encoding="utf-8").replace("# Inventário", "# MARCA-ANTERIOR", 1),
                               encoding="utf-8")
        self.dfinal = next(p for p in Path(self.cfg.derived_dir).iterdir() if not p.name.startswith("."))
        (self.dfinal / "findings.json").write_text("[]  # MARCA-ANTERIOR", encoding="utf-8")

    def falha_ao_mover(self, quando, erro=OSError):
        from unittest import mock
        real = obsidian._rename_retry

        def fake(src, dst, *a, **k):
            if quando(Path(src), Path(dst)):
                raise OSError("falha simulada")
            return real(src, dst, *a, **k)
        with mock.patch.object(obsidian, "_rename_retry", side_effect=fake), self.assertRaises(erro) as cm:
            self.env.render(self.cfg)
        return cm.exception

    def confere_anterior(self):
        self.assertIn("MARCA-ANTERIOR", self.indice.read_text(encoding="utf-8"), "vault anterior devolvido")
        self.assertIn("MARCA-ANTERIOR", (self.dfinal / "findings.json").read_text(encoding="utf-8"),
                      "derivados anteriores devolvidos")
        sobras = [p.name for base in (self.cfg.vault_dir.parent, Path(self.cfg.derived_dir), Path(self.cfg.vault_root))
                  for p in base.iterdir() if re.match(r"\.(dvinv|old-|staging-|.*\.dvinv-old)", p.name)]
        self.assertEqual(sobras, [], "sem backup, cópia de trabalho ou staging esquecidos")

    def test_falha_ao_publicar_os_derivados_devolve_os_dois(self):
        self.falha_ao_mover(lambda src, dst: src.name.startswith(".staging-"))
        self.confere_anterior()

    def test_falha_ao_publicar_o_vault_devolve_os_dois(self):
        self.falha_ao_mover(lambda src, dst: dst == self.cfg.vault_dir and ".dvinv-render-" in str(src))
        self.confere_anterior()

    def test_destino_dos_derivados_preso_nao_impede_devolver_o_vault(self):
        """Revisão do PR #4: com o destino dos derivados preso (falha também ao devolver), a restauração parava no
        primeiro erro e o vault ficava só no backup."""
        e = self.falha_ao_mover(lambda src, dst: dst == self.dfinal, erro=SystemExit)
        self.assertIn("MARCA-ANTERIOR", self.indice.read_text(encoding="utf-8"), "vault devolvido mesmo assim")
        self.assertIn("não foi possível devolver tudo", str(e))
        bak = [p for p in Path(self.cfg.derived_dir).iterdir() if p.name.startswith(".old-")]
        self.assertEqual(len(bak), 1)
        self.assertIn(str(bak[0]), str(e), "a mensagem diz onde está o anterior")
        self.assertIn("MARCA-ANTERIOR", (bak[0] / "findings.json").read_text(encoding="utf-8"))
        self.assertFalse(any(".dvinv-old-" in p.name for p in self.cfg.vault_dir.parent.iterdir()), "backup do vault voltou")

    def test_sem_falha_publica_os_dois(self):
        self.env.render(self.cfg)
        self.assertNotIn("MARCA-ANTERIOR", self.indice.read_text(encoding="utf-8"))
        self.assertNotIn("MARCA-ANTERIOR", (self.dfinal / "findings.json").read_text(encoding="utf-8"))


class TestCuradoriaSegueAChave(unittest.TestCase):
    """Revisão do PR #3: quando o nome da nota muda (encurtamento do Windows, componente renomeado, vault em outra
    pasta), status e anotação vão para a nota nova, e a antiga sai — antes ficavam duas notas para a mesma chave."""

    def test_vault_existente_com_nomes_encurtados(self):
        from unittest import mock
        env = Env()
        self.addCleanup(env.close)
        cfg = env.cfg()
        env.extract(cfg)
        env.render(cfg)
        nota = next(p for p in (cfg.vault_dir / "Processos").rglob("*.md") if "Sync conta" in p.name)
        texto = nota.read_text(encoding="utf-8")
        chave = re.search(r"^chave: (.+)$", texto, re.M).group(1)
        nota.write_text(texto.replace("\n---\n", "\nstatus: em revisão\n---\n", 1)
                        + "\nANOTACAO-DO-ANALISTA\n", encoding="utf-8")
        # nota do time fora da pasta do ambiente, com link manual para a nota que vai mudar de nome
        time_note = Path(cfg.vault_root) / "Time" / "Reunião.md"
        time_note.parent.mkdir(parents=True)
        time_note.write_text(f"Decidido em [[{nota.stem}]].\n", encoding="utf-8")
        outra = next(p for p in (cfg.vault_dir / "Processos").rglob("*.md") if "Atualiza projeto" in p.name)
        outra.write_text(outra.read_text(encoding="utf-8") + "\nANOTADA-SEM-LINK\n", encoding="utf-8")
        with mock.patch.object(obsidian, "TITLE_MAX", 12):  # como o encurtamento do Windows numa raiz longa
            v, out = env.render(cfg)
        red = nota.read_text(encoding="utf-8")
        self.assertTrue(red.startswith("---\ntipo: redirecionamento\n"), "link manual: fica o redirecionamento")
        self.assertFalse(outra.exists(), "sem link: a nota antiga saiu")
        self.assertEqual(time_note.read_text(encoding="utf-8"), f"Decidido em [[{nota.stem}]].\n")
        self.assertIn("1 redirecionamento(s) mantido(s) para links manuais", out)
        por_chave = {}
        for p in cfg.vault_dir.rglob("*.md"):
            m = re.search(r"^chave: (.+)$", p.read_text(encoding="utf-8"), re.M)
            if m:
                por_chave.setdefault(m.group(1), []).append(p.name)
        self.assertEqual({k: n for k, n in por_chave.items() if len(n) > 1}, {}, "uma nota por chave")
        nova = cfg.vault_dir.parent.parent / (v.paths[("process", chave.split(":", 1)[1])] + ".md")
        self.assertEqual(nova.parent, nota.parent)
        self.assertLess(len(nova.stem), len(nota.stem))
        t = nova.read_text(encoding="utf-8")
        self.assertIn("status: em revisão", t)
        self.assertIn("ANOTACAO-DO-ANALISTA", t)
        self.assertIn("mudaram de nome; status e anotações foram junto", out)
        self.assertFalse((cfg.vault_dir / "Notas fora do inventário atual.md").exists())

    def notas(self, specs):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        pasta = tmp / "Dataverse" / "X" / "Processos"
        pasta.mkdir(parents=True)
        for nome, key, status, txt in specs:
            st = f"status: {status}\n" if status else ""
            (pasta / f"{nome}.md").write_text(f"---\nambiente: X\nchave: {key}\n{st}---\n# {nome}\n\n"
                                              f"{obsidian.MANUAL}\n\n## Notas do analista\n\n{txt}\n", encoding="utf-8")
        v = obsidian.Vault(tmp, "Dataverse/X", "X")
        v.index_existing()
        return v, pasta

    def test_caminho_reaproveitado_por_outro_componente_nao_apaga_a_curadoria(self):
        """Revisão do PR #4: o 1 saiu do inventário e o 2 ocupou o nome dele; a nota do 1 era sobrescrita e a
        anotação só ficava em memória (nem na nota nova nem nas órfãs)."""
        v, pasta = self.notas([("A", "process:1", "s1", "NOTA-DO-1"), ("C", "process:3", None, "")])
        v.write(v.reserve("process", "2", "Processos", "A"), {}, "# A")
        v.write(v.reserve("process", "4", "Processos", "C"), {}, "# C")
        obsidian.prune_orphans(v)
        a = (pasta / "A.md").read_text(encoding="utf-8")
        self.assertIn("chave: process:2", a)
        self.assertNotIn("NOTA-DO-1", a)
        self.assertEqual(v.orphans_kept, ["Processos/A (2).md"], "a nota do 1 ficou como órfã, listada")
        self.assertIn("NOTA-DO-1", (pasta / "A (2).md").read_text(encoding="utf-8"))
        self.assertFalse((pasta / "C (2).md").exists(), "a do 3, sem curadoria, foi removida")
        self.assertEqual(sorted(p.name for p in pasta.iterdir()), ["A (2).md", "A.md", "C.md"])

    def test_vault_ja_duplicado_prefere_a_nota_com_curadoria(self):
        """Revisão do PR #4: com duas notas da mesma chave (versão anterior), o render ficava com a cópia vazia
        do caminho atual. Status sozinho também é curadoria."""
        v, pasta = self.notas([("Novo", "process:1", None, ""), ("Antigo", "process:1", "s1", "NOTA-DO-1"),
                               ("Novo2", "process:2", None, ""), ("Antigo2", "process:2", "s2", "")])
        v.write(v.reserve("process", "1", "Processos", "Novo"), {}, "# Novo")
        v.write(v.reserve("process", "2", "Processos", "Novo2"), {}, "# Novo2")
        novo, novo2 = (pasta / "Novo.md").read_text(encoding="utf-8"), (pasta / "Novo2.md").read_text(encoding="utf-8")
        self.assertIn("NOTA-DO-1", novo)
        self.assertIn("status: s1", novo)
        self.assertIn("status: s2", novo2)
        obsidian.prune_orphans(v)  # sem link manual para elas, os redirecionamentos saem
        self.assertFalse((pasta / "Antigo.md").exists() or (pasta / "Antigo2.md").exists())

    def test_duplicata_e_caminho_reaproveitado_juntos(self):
        """Revisão do PR #5: nota vazia em A e anotada em Antigo, do mesmo componente; outro componente ocupa A. A
        nota vazia movida virava a referência da chave, B nascia vazia e a anotada ficava órfã."""
        v, pasta = self.notas([("A", "process:1", None, ""), ("Antigo", "process:1", "s1", "NOTA-DO-1")])
        v.write(v.reserve("process", "2", "Processos", "A"), {}, "# A")
        v.write(v.reserve("process", "1", "Processos", "B"), {}, "# B")
        obsidian.prune_orphans(v)
        b = (pasta / "B.md").read_text(encoding="utf-8")
        self.assertIn("NOTA-DO-1", b)
        self.assertIn("status: s1", b)
        self.assertEqual(v.orphans_kept, [], "o componente existe: nada de órfã")
        self.assertEqual(sorted(p.name for p in pasta.iterdir()), ["A.md", "B.md"])

    def test_duas_duplicatas_com_curadoria_sao_juntadas(self):
        """Duas notas da mesma chave, as duas com texto e properties: nada é descartado em silêncio."""
        v, pasta = self.notas([("Atual", "process:1", "s1", "TEXTO-ATUAL"), ("Velho", "process:1", "s9", "TEXTO-VELHO")])
        velho = pasta / "Velho.md"
        velho.write_text(velho.read_text(encoding="utf-8").replace("status: s9\n", "status: s9\nresponsavel: Ana\n"),
                         encoding="utf-8")
        v.write(v.reserve("process", "1", "Processos", "Atual"), {}, "# Atual")
        t = (pasta / "Atual.md").read_text(encoding="utf-8")
        self.assertIn("status: s1", t, "a property da nota atual vale")
        self.assertIn("responsavel: Ana", t, "a que só a outra tinha vem junto")
        self.assertIn("TEXTO-ATUAL", t)
        self.assertIn("### Trazido de `Velho` (outra nota deste componente)", t)
        self.assertIn("- `status` na outra nota: s9", t)
        self.assertIn("TEXTO-VELHO", t)
        obsidian.prune_orphans(v)
        self.assertFalse(velho.exists())
        v2 = obsidian.Vault(v.root, "Dataverse/X", "X")  # de novo, sem mudança: não junta outra vez
        v2.index_existing()
        v2.write(v2.reserve("process", "1", "Processos", "Atual"), {}, "# Atual")
        self.assertEqual((pasta / "Atual.md").read_text(encoding="utf-8").count("TEXTO-VELHO"), 1)

    def test_nome_temporario_cabe_no_limite_do_windows(self):
        """Revisão do PR #5: nota que já terminava em " (2)" ganhava outro sufixo e passava de 259 caracteres."""
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        v = obsidian.Vault(tmp, "Dataverse/X", "X")
        limite = len(str(tmp)) + 1 + len("Dataverse/X/Processos/Business Process Flows/") + len(obsidian.NAME_SUFFIX) + 45
        v.limit_paths(len(str(tmp)), limit=limite)
        pasta = tmp / "Dataverse" / "X" / "Processos"
        pasta.mkdir(parents=True)
        stem = "n" * (v.path_room - len("Dataverse/X/Processos/") - len(".md") - 4) + " (2)"
        cheio = pasta / f"{stem}.md"
        cheio.write_text(f"---\nambiente: X\nchave: process:1\n---\n# x\n\n{obsidian.MANUAL}\n\nNOTA\n", encoding="utf-8")
        self.assertEqual(len(str(cheio)), limite)
        v.index_existing()
        rel = f"Dataverse/X/Processos/{stem}"
        v._park(cheio, rel, "process:1")
        novo = [p for p in pasta.iterdir()]
        self.assertEqual(len(novo), 1)
        self.assertLessEqual(len(str(novo[0])), limite)
        self.assertRegex(novo[0].name, r" \(\d+\)\.md$")
        self.assertNotEqual(novo[0].name, cheio.name)
        self.assertEqual(v.prev_by_key["process:1"], [novo[0].relative_to(tmp).as_posix()[:-3]])
        self.assertIn("NOTA", novo[0].read_text(encoding="utf-8"))

    def test_link_manual_para_a_nota_que_saiu_vira_redirecionamento(self):
        """Revisão do PR #6: a seção de Velho.md ia para Atual.md, mas o link manual [[Velho#Decisão Velho]] de outra
        nota quebrava. Fica um redirecionamento enquanto houver link; nota do time não é alterada."""
        v, pasta = self.notas([("Atual", "process:1", "s1", "TEXTO-ATUAL"),
                               ("Velho", "process:1", None, "## Decisão Velho\n\nTEXTO-VELHO"),
                               ("Sozinho", "process:2", "s2", "")])
        time_note = pasta.parent / "Reunião.md"  # nota do time (sem o marcador do dvinv)
        time_note.write_text("Ver [[Velho#Decisão Velho|a decisão]] e [o resto](Processos/Sozinho.md).\n", encoding="utf-8")
        v.write(v.reserve("process", "1", "Processos", "Atual"), {}, "# Atual")
        v.write(v.reserve("process", "2", "Processos", "Sozinho novo"), {}, "# Sozinho novo")
        obsidian.prune_orphans(v)
        red = (pasta / "Velho.md").read_text(encoding="utf-8")
        self.assertTrue(red.startswith("---\ntipo: redirecionamento\npara: process:1\nsecoes:\n- Decisão Velho\n---\n"), red)
        self.assertIn("[[Dataverse/X/Processos/Atual|Atual]]", red)
        self.assertIn("- [[Dataverse/X/Processos/Atual#Decisão Velho|Decisão Velho]]", red)
        self.assertIn("## Decisão Velho", (pasta / "Atual.md").read_text(encoding="utf-8"), "a âncora existe na nota nova")
        self.assertIn("[[Dataverse/X/Processos/Sozinho novo|", (pasta / "Sozinho.md").read_text(encoding="utf-8"),
                      "link Markdown também conta")
        self.assertEqual(sorted(v.redirects_kept), ["Processos/Sozinho.md", "Processos/Velho.md"])
        self.assertEqual(time_note.read_text(encoding="utf-8"),
                         "Ver [[Velho#Decisão Velho|a decisão]] e [o resto](Processos/Sozinho.md).\n")
        self.assertEqual(v.orphans_kept, [], "redirecionamento não é órfã")
        # o link some: na execução seguinte o redirecionamento sai
        time_note.write_text("sem links\n", encoding="utf-8")
        v2 = obsidian.Vault(v.root, "Dataverse/X", "X")
        v2.index_existing()
        self.assertNotIn("process:1", [k for k, r in v2.prev_by_key.items() if any("Velho" in x for x in r)])
        v2.write(v2.reserve("process", "1", "Processos", "Atual"), {}, "# Atual")
        v2.write(v2.reserve("process", "2", "Processos", "Sozinho novo"), {}, "# Sozinho novo")
        obsidian.prune_orphans(v2)
        self.assertFalse((pasta / "Velho.md").exists() or (pasta / "Sozinho.md").exists())

    def test_limite_do_windows_conta_em_utf16(self):
        """Revisão do PR #6: emoji vale 2 unidades no caminho do Windows; com len() o nome parecia caber."""
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        v = obsidian.Vault(tmp, "Dataverse/X", "X")
        limite = obsidian.u16(tmp) + 1 + len("Dataverse/X/Processos/Business Process Flows/") + len(obsidian.NAME_SUFFIX) + 45
        v.limit_paths(obsidian.u16(tmp), limit=limite)
        cabe = lambda rel, extra=0: obsidian.u16(tmp) + 1 + obsidian.u16(rel) + 3 + extra <= limite  # noqa: E731
        # reserva: título só de emoji
        rel = v.reserve("process", "9", "Processos", "😀" * 80)
        self.assertTrue(cabe(rel, len(" (999)")), (obsidian.u16(rel), limite))
        self.assertEqual(obsidian.cut16("a😀b", 2), "a", "não parte o emoji")
        # nome temporário de uma nota que já enche o limite em UTF-16
        pasta = tmp / "Dataverse" / "X" / "Processos"
        pasta.mkdir(parents=True, exist_ok=True)
        resto = v.path_room - obsidian.u16("Dataverse/X/Processos/") - 3 - 4
        stem = "😀" * (resto // 2) + "n" * (resto % 2) + " (2)"
        cheio = pasta / f"{stem}.md"
        cheio.write_text(f"---\nambiente: X\nchave: process:1\n---\n# x\n\n{obsidian.MANUAL}\n\nNOTA\n", encoding="utf-8")
        self.assertEqual(obsidian.u16(cheio), limite)
        v.index_existing()
        v._park(cheio, f"Dataverse/X/Processos/{stem}", "process:1")
        novo = [p for p in pasta.iterdir()]
        self.assertEqual(len(novo), 1)
        self.assertLessEqual(obsidian.u16(novo[0]), limite)

    def run_vault(self, root, writes):
        v = obsidian.Vault(root, "Dataverse/X", "X")
        v.index_existing()
        for key, title in writes:
            v.reserve("process", key, "Processos", title)
        for key, _ in writes:
            v.write(v.paths[("process", key)], {}, f"# {key}")
        obsidian.prune_orphans(v)
        return v

    def test_segunda_renomeacao_redireciona_pela_chave(self):
        """Revisão consolidada (c6bf778): A → B → C deixava o redirecionamento de A apontando para B, que já não
        existia. O destino é resolvido pela chave a cada render."""
        v, pasta = self.notas([("A", "process:1", "s1", "## Decisão\n\nTEXTO")])
        (pasta.parent / "Time.md").write_text("Ver [[A#Decisão]].\n", encoding="utf-8")
        self.run_vault(v.root, [("1", "B")])
        self.assertIn("[[Dataverse/X/Processos/B|B]]", (pasta / "A.md").read_text(encoding="utf-8"))
        self.run_vault(v.root, [("1", "C")])  # segunda renomeação; ninguém aponta para B
        a = (pasta / "A.md").read_text(encoding="utf-8")
        self.assertIn("[[Dataverse/X/Processos/C|C]]", a)
        self.assertIn("- [[Dataverse/X/Processos/C#Decisão|Decisão]]", a)
        self.assertNotIn("Processos/B", a)
        self.assertFalse((pasta / "B.md").exists())
        self.assertIn("TEXTO", (pasta / "C.md").read_text(encoding="utf-8"))
        self.run_vault(v.root, [])  # o componente saiu do inventário: o redirecionamento diz isso
        a = (pasta / "A.md").read_text(encoding="utf-8")
        self.assertIn("não está mais no inventário", a)
        self.assertIn("[[Dataverse/X/Processos/C|C]]", a, "aponta para a nota órfã que guarda a anotação")

    def test_links_relativos(self):
        """Revisão consolidada: ../Processos/A.md não era resolvido a partir da nota que tem o link."""
        v, pasta = self.notas([("A", "process:1", "s1", "x"), ("B", "process:2", "s2", "y"), ("D", "process:4", "s4", "w")])
        time_dir = pasta.parent / "Time" / "Atas"
        time_dir.mkdir(parents=True)
        (time_dir / "Ata.md").write_text("[a](../../Processos/A.md) [[../../Processos/B|b]] [d](<../Processos/D.md>)\n",
                                         encoding="utf-8")
        v = self.run_vault(v.root, [("1", "A2"), ("2", "B2"), ("4", "D2")])
        self.assertEqual(sorted(v.redirects_kept), ["Processos/A.md", "Processos/B.md"],
                         "D: ../Processos/D.md a partir de Time/Atas não é Processos/D")

    def test_nome_reaproveitado_com_link_antigo_avisa(self):
        """Revisão consolidada: quando outro componente ocupa o nome, o link antigo abria o componente novo sem
        aviso. Com link manual antigo, a nota nova avisa e guarda `nome_anterior` até o analista revisar."""
        v, pasta = self.notas([("A", "process:1", "s1", "ANOTACAO-DO-1"), ("S", "process:3", None, "")])
        (pasta.parent / "Time.md").write_text("Decidido em [[A]].\n", encoding="utf-8")
        v = self.run_vault(v.root, [("2", "A"), ("4", "S")])
        a = (pasta / "A.md").read_text(encoding="utf-8")
        self.assertIn("chave: process:2", a)
        self.assertIn("nome_anterior: process:1", a)
        self.assertIn("> [!warning] Nome reaproveitado", a)
        self.assertIn("(`process:1`), que não está mais no inventário", a)
        self.assertEqual(v.reuse_flagged, ["Dataverse/X/Processos/A"])
        self.assertNotIn("nome_anterior", (pasta / "S.md").read_text(encoding="utf-8"), "sem link antigo: sem aviso")
        self.assertIn("ANOTACAO-DO-1", (pasta / "A (2).md").read_text(encoding="utf-8"), "a anotação do 1 ficou órfã")
        v = self.run_vault(v.root, [("2", "A"), ("4", "S")])  # próxima extração: o aviso continua
        a = (pasta / "A.md").read_text(encoding="utf-8")
        self.assertEqual(a.count("Nome reaproveitado"), 1)
        (pasta / "A.md").write_text(a.replace("nome_anterior: process:1\n", ""), encoding="utf-8")  # o analista revisou
        self.run_vault(v.root, [("2", "A"), ("4", "S")])
        self.assertNotIn("Nome reaproveitado", (pasta / "A.md").read_text(encoding="utf-8"))
        # com o componente antigo ainda no inventário (renomeado), o aviso aponta para onde ele está
        v2, pasta2 = self.notas([("A", "process:1", None, "")])
        (pasta2.parent / "Time.md").write_text("[[A]]\n", encoding="utf-8")
        self.run_vault(v2.root, [("2", "A"), ("1", "A novo")])
        self.assertIn("hoje em [[Dataverse/X/Processos/A novo|A novo]]", (pasta2 / "A.md").read_text(encoding="utf-8"))

    def test_status_gerado_pelo_kit_nao_e_curadoria(self):
        """Achado nasce com `status: aberto`; contar isso como curadoria guardava todo achado resolvido como órfão."""
        v, pasta = self.notas([("F1", "finding:X-01", "aberto", ""), ("F2", "finding:X-02", "em análise", "")])
        v = self.run_vault(v.root, [])
        self.assertFalse((pasta / "F1.md").exists())
        self.assertEqual(v.orphans_kept, ["Processos/F2.md"], "status mudado pelo analista é curadoria")

    def test_redirecionamento_ocupado_por_outro_componente_avisa(self):
        """Revisão do PR #8: A.md era um redirecionamento para o componente 1 (agora em B) e um terceiro componente
        ocupou A sem aviso — o link antigo abria o componente errado e o conferir não sinalizava."""
        from dvinv import conferir
        v, pasta = self.notas([("A", "process:1", "s1", "ANOTACAO-DO-1")])
        (pasta.parent / "Time.md").write_text("Decidido em [[A]].\n", encoding="utf-8")
        self.run_vault(v.root, [("1", "B")])  # A vira redirecionamento para o 1
        self.assertIn("para: process:1", (pasta / "A.md").read_text(encoding="utf-8"))
        fora = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, fora, ignore_errors=True)
        antes = fora / "Dataverse" / "X"  # a cópia "antes" fica fora da raiz do vault
        shutil.copytree(pasta.parent, antes)
        v = self.run_vault(v.root, [("1", "B"), ("3", "A")])  # o 3 ocupa A
        a = (pasta / "A.md").read_text(encoding="utf-8")
        self.assertIn("chave: process:3", a)
        self.assertIn("nome_anterior: process:1", a)
        self.assertIn("> [!warning] Nome reaproveitado", a)
        self.assertIn("hoje em [[Dataverse/X/Processos/B|B]]", a)
        self.assertEqual(v.reuse_flagged, ["Dataverse/X/Processos/A"])
        self.assertIn("ANOTACAO-DO-1", (pasta / "B.md").read_text(encoding="utf-8"))
        rep = conferir.compare(antes, pasta.parent)
        self.assertEqual(rep["links_trocaram"], [], "sinalizado: o conferir aceita")
        # sem o aviso, o conferir aponta a troca silenciosa
        (pasta / "A.md").write_text(a.replace("nome_anterior: process:1\n", ""), encoding="utf-8")
        rep = conferir.compare(antes, pasta.parent)
        self.assertEqual(rep["links_trocaram"], [("a", ["process:1"], ["process:3"])])
        self.assertIn("passaram a abrir outro componente sem aviso", "; ".join(conferir.problems(rep)))

    def test_componente_volta_ao_nome_do_proprio_redirecionamento(self):
        v, pasta = self.notas([("A", "process:1", "s1", "ANOTACAO-DO-1")])
        (pasta.parent / "Time.md").write_text("[[A]]\n", encoding="utf-8")
        self.run_vault(v.root, [("1", "B")])
        v = self.run_vault(v.root, [("1", "A")])  # voltou ao nome antigo
        a = (pasta / "A.md").read_text(encoding="utf-8")
        self.assertIn("chave: process:1", a)
        self.assertIn("ANOTACAO-DO-1", a)
        self.assertNotIn("Nome reaproveitado", a)
        self.assertNotIn("tipo: redirecionamento", a)
        self.assertFalse((pasta / "B.md").exists() and "tipo: redirecionamento" not in (pasta / "B.md").read_text(encoding="utf-8"))

    def test_nomes_trocados_entre_dois_componentes(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        pasta = tmp / "Dataverse" / "X" / "Processos"
        pasta.mkdir(parents=True)
        for nome, key, txt in (("A", "process:1", "NOTA-DO-1"), ("B", "process:2", "NOTA-DO-2")):
            (pasta / f"{nome}.md").write_text(f"---\nambiente: X\nchave: {key}\nstatus: s{key[-1]}\n---\n# {nome}\n\n"
                                              f"{obsidian.MANUAL}\n\n## Notas do analista\n\n{txt}\n", encoding="utf-8")
        v = obsidian.Vault(tmp, "Dataverse/X", "X")
        v.index_existing()
        r2 = v.reserve("process", "2", "Processos", "A")  # o 2 agora se chama A
        r1 = v.reserve("process", "1", "Processos", "B")  # e o 1, B
        v.write(r2, {}, "# A")
        v.write(r1, {}, "# B")
        a, b = (pasta / "A.md").read_text(encoding="utf-8"), (pasta / "B.md").read_text(encoding="utf-8")
        self.assertIn("chave: process:2", a)
        self.assertIn("NOTA-DO-2", a)
        self.assertIn("status: s2", a)
        self.assertNotIn("NOTA-DO-1", a)
        self.assertIn("chave: process:1", b)
        self.assertIn("NOTA-DO-1", b)
        self.assertIn("status: s1", b)


class TestCoberturaEAmbienteNoRender(unittest.TestCase):
    """Revisão consolidada (c6bf778): falha de coleta virava falsa remoção, e snapshot de um ambiente podia ser
    publicado com o rótulo de outro."""

    def setUp(self):
        self.env = Env()
        self.addCleanup(self.env.close)
        self.cfg = self.env.cfg()
        self.env.extract(self.cfg)
        self.env.render(self.cfg)

    def notas_de_processo(self):
        return {p.relative_to(self.cfg.vault_dir).as_posix(): p.read_text(encoding="utf-8")
                for p in (self.cfg.vault_dir / "Processos").rglob("*.md")}

    def test_etapa_que_falhou_nao_remove_nem_orfaniza(self):
        from dvinv import collectors as C
        antes = self.notas_de_processo()
        self.assertGreaterEqual(len(antes), 5)
        i = [n for n, _ in C.REGISTRY].index("processes")
        orig = C.REGISTRY[i]

        def quebra(ctx):
            raise RuntimeError("falha simulada")
        C.REGISTRY[i] = ("processes", quebra)
        try:
            _, manifest, _ = self.env.extract(self.cfg)
        finally:
            C.REGISTRY[i] = orig
        self.assertEqual(manifest["collectors"]["processes"]["status"], "falhou")
        v, out = self.env.render(self.cfg)
        self.assertEqual(self.notas_de_processo(), antes, "notas da etapa sem cobertura ficam como estavam")
        self.assertFalse((self.cfg.vault_dir / "Notas fora do inventário atual.md").exists())
        self.assertIn("mantidas como estavam: etapa(s) sem cobertura completa", out)
        self.assertIn("processes", out)

    def test_snapshot_de_outro_ambiente_e_recusado_antes_de_gravar(self):
        indice = (self.cfg.vault_dir / "00 Índice.md").read_text(encoding="utf-8")
        outro = self.env.cfg({"url": "https://outro.crm.dynamics.com"})
        with self.assertRaises(SystemExit) as cm:
            self.env.render(outro)
        self.assertIn("é de outro ambiente", str(cm.exception))
        self.assertIn("Nada foi gravado", str(cm.exception))
        self.assertEqual((self.cfg.vault_dir / "00 Índice.md").read_text(encoding="utf-8"), indice)


class TestEdicaoDuranteORender(unittest.TestCase):
    """Revisão consolidada: anotação salva no vault depois da cópia sumia na troca; e duas configurações com
    raw_dir diferente travavam separadamente o mesmo vault."""

    def test_edicao_depois_da_copia_impede_a_publicacao(self):
        from unittest import mock
        env = Env()
        self.addCleanup(env.close)
        cfg = env.cfg()
        env.extract(cfg)
        env.render(cfg)
        nota = next((cfg.vault_dir / "Processos").rglob("*.md"))
        real = obsidian._render_into

        def edita_no_meio(v, d):
            nota.write_text(nota.read_text(encoding="utf-8") + "\nEDITADO-NO-OBSIDIAN\n", encoding="utf-8")
            return real(v, d)
        with mock.patch.object(obsidian, "_render_into", side_effect=edita_no_meio), self.assertRaises(SystemExit) as cm:
            env.render(cfg)
        self.assertIn("o vault mudou durante o render", str(cm.exception))
        self.assertIn("EDITADO-NO-OBSIDIAN", nota.read_text(encoding="utf-8"), "a edição continua no vault")
        self.assertEqual([p.name for p in Path(cfg.vault_root).iterdir() if p.name.startswith(".dvinv-render")], [])
        env.render(cfg)  # sem edição concorrente, publica — e a anotação abaixo do marcador continua
        self.assertIn("EDITADO-NO-OBSIDIAN", nota.read_text(encoding="utf-8"))

    def test_trava_pelo_destino_do_vault(self):
        import dataclasses
        from dvinv import cli
        env = Env()
        self.addCleanup(env.close)
        cfg = env.cfg()
        outro = dataclasses.replace(cfg, raw_dir=Path(env.tmp) / "outro" / "_raw")
        with cli.run_lock(cfg):
            with self.assertRaises(SystemExit) as cm:
                with cli.run_lock(outro):
                    pass
            self.assertIn("outra execução em andamento", str(cm.exception))
        self.assertFalse(any(p.exists() for p in cli.lock_paths(cfg) + cli.lock_paths(outro)), "travas liberadas")
        with cli.run_lock(outro):  # liberado: entra
            pass


class TestConferirPublicacao(unittest.TestCase):
    """`dvinv conferir`: antes × depois de uma publicação (piloto) — curadoria, links manuais e derivados."""

    def test_publicacao_sem_perda_e_com_perda(self):
        from unittest import mock
        from dvinv import cli, conferir
        env = Env()
        self.addCleanup(env.close)
        cfg = env.cfg()
        env.extract(cfg)
        env.render(cfg)
        nota = next(p for p in (cfg.vault_dir / "Processos").rglob("*.md") if "Sync conta" in p.name)
        nota.write_text(nota.read_text(encoding="utf-8").replace("\n---\n", "\nstatus: em revisão\n---\n", 1)
                        + "\nDECISAO-DO-ANALISTA\n", encoding="utf-8")
        time_note = Path(cfg.vault_root) / "Time" / "Ata.md"
        time_note.parent.mkdir(parents=True)
        time_note.write_text(f"[[{nota.stem}]]\n", encoding="utf-8")
        antes_root = Path(env.tmp) / "antes"
        shutil.copytree(cfg.vault_root, antes_root, ignore=shutil.ignore_patterns(".*"))
        antes = antes_root / cfg.vault_dir.relative_to(cfg.vault_root)
        der = next(p for p in Path(cfg.derived_dir).iterdir() if not p.name.startswith("."))
        with mock.patch.object(obsidian, "TITLE_MAX", 12):  # nomes mudam: curadoria migra, link vira redirecionamento
            env.render(cfg)
        rep = conferir.compare(antes, cfg.vault_dir, der, der)
        self.assertEqual(conferir.problems(rep), [], conferir.text(rep))
        self.assertEqual(rep["curadoria_perdida"], [])
        self.assertEqual(rep["links_quebrados"], [])
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            self.assertEqual(cli.main(["conferir", "--antes", str(antes), "--depois", str(cfg.vault_dir)]), 0)
        self.assertIn("Resultado: nada perdido", buf.getvalue())
        # perda simulada: o texto do analista some da nota nova e o redirecionamento é apagado
        nova = next(p for p in (cfg.vault_dir / "Processos").rglob("*.md")
                    if "DECISAO-DO-ANALISTA" in p.read_text(encoding="utf-8"))
        nova.write_text(nova.read_text(encoding="utf-8").replace("DECISAO-DO-ANALISTA", ""), encoding="utf-8")
        nota.unlink()
        rep = conferir.compare(antes, cfg.vault_dir, der, Path(env.tmp) / "sem-derivados")
        self.assertEqual([(k, f) for k, _, f in rep["curadoria_perdida"]],
                         [(re.search(r"^chave: (.+)$", nova.read_text(encoding="utf-8"), re.M).group(1), ["texto do analista"])])
        self.assertEqual(rep["links_quebrados"], [nota.stem.lower()])
        self.assertEqual(len(conferir.problems(rep)), 3, conferir.problems(rep))
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(cli.main(["conferir", "--antes", str(antes), "--depois", str(cfg.vault_dir)]), 1)


class TestMensagemDaActionEVersaoDoKit(unittest.TestCase):
    """Mensagem da Action clássica com o prefixo do publicador; versão do kit e extras efetivos no vault."""

    def test_mensagem_da_action_vem_do_sdkmessage(self):
        from dvinv.collectors.processes import action_message
        from dvinv.render.obsidian import contract_block
        com = {"uniquename": "Buscar", "_sdkmessageid_value@OData.Community.Display.V1.FormattedValue": "contoso_Buscar"}
        self.assertEqual(action_message(com), ("contoso_Buscar", True))
        self.assertEqual(action_message({"uniquename": "Buscar"}), ("Buscar", False))
        md = "\n".join(contract_block({"chamada": "Action (POST)", "mensagem": "contoso_Buscar", "mensagem_completa": True,
                                       "entrada": [], "saida": []}))
        self.assertIn("- Mensagem: `contoso_Buscar`\n", md)
        md = "\n".join(contract_block({"chamada": "Action (POST)", "mensagem": "Buscar", "entrada": [], "saida": []}))
        self.assertIn("- Mensagem: `Buscar` (nome do workflow, sem o prefixo do publicador", md,
                      "snapshot anterior (sem mensagem_completa): avisa")

    def test_consulta_pede_o_sdkmessage_e_segue_sem_ele_se_recusado(self):
        from dvinv.collectors import processes
        pedidos = []

        class C:
            def get_first_ok(self, *paths):
                pedidos.extend(paths)
                raise RuntimeError("parar aqui")
        ctx = type("Ctx", (), {"client": C(), "scope": None, "cfg": None, "data": {}})()
        with self.assertRaises(RuntimeError):
            processes.collect_processes(ctx)
        self.assertIn(",_sdkmessageid_value&", pedidos[0])
        self.assertNotIn("_sdkmessageid_value", pedidos[1])

    def test_extras_efetivos_e_versao_no_vault(self):
        from dvinv import __version__
        from dvinv.config import effective_extras
        self.assertEqual(__version__, "0.6.0")
        self.assertEqual(effective_extras({}), [])
        self.assertEqual(effective_extras({"users": True}), ["usuarios"], "dado pessoal conta com qualquer opção dele")
        self.assertEqual(effective_extras({"storage": True, "solution_history": True}), ["armazenamento", "historico"])
        env = Env()
        self.addCleanup(env.close)
        cfg = env.cfg()
        cfg.deep["users"] = True  # ligado pelo ajuste fino, sem `extras:` (como no vault de 14/12)
        _, manifest, _ = env.extract(cfg)
        self.assertEqual(manifest["kit_version"], "0.6.0")
        self.assertIn("usuarios", manifest["extras_efetivos"])
        env.render(cfg)
        amb = (cfg.vault_dir / "01 Ambiente.md").read_text(encoding="utf-8")
        self.assertIn("versao_kit: 0.6.0", amb)
        self.assertIn("> [!warning] Dado pessoal coletado", amb)
        self.assertIn("ligado pelo ajuste fino `deep:`", amb)
        self.assertRegex(amb, r"extras:\n(- .+\n)*- usuarios\n")
        self.assertIn("versao_kit: 0.6.0", (cfg.vault_dir / "00 Índice.md").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
