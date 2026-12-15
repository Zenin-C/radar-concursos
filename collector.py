#!/usr/bin/env python3
"""Radar de Concursos: coleta noticias (Google News RSS), classifica e grava data/concursos.json."""
import hashlib, html, json, re, sys, urllib.parse, urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

OUT = Path("data/concursos.json")
KEEP_DAYS = 45
QUERIES = [
    "concursos abertos Rio de Janeiro inscrições",
    "concursos abertos São Paulo inscrições",
    "concursos abertos Minas Gerais inscrições",
    "concursos previstos 2027 Rio de Janeiro",
    "concursos previstos 2027 São Paulo",
    "concursos previstos 2027 Minas Gerais",
    "CNU Concurso Nacional Unificado edital",
    "concurso economista edital",
    "concurso tribunal de contas auditor edital",
    "concurso TCE-RJ OR TCM-RJ OR Seplag-RJ OR Sefaz-RJ OR ALERJ",
    "concurso Prefeitura do Rio de Janeiro edital",
    "concurso Sefaz SP OR TCE-SP OR TCM-SP OR Prefeitura de São Paulo",
    "concurso Sefaz MG OR TCE-MG OR ALMG OR Prefeitura de Belo Horizonte",
    "concurso Receita Federal OR Banco Central OR BNDES OR IBGE edital",
]
VERSION = 2
MESES = {m: i + 1 for i, m in enumerate("janeiro fevereiro março abril maio junho julho agosto setembro outubro novembro dezembro".split())}
UF_RE = {"RJ": r"\b(rj|rio de janeiro|fluminense)\b", "SP": r"\b(sp|são paulo|paulista)\b", "MG": r"\b(mg|minas gerais|mineir[oa])\b"}
NAC_RE = r"\b(cnu|nacional unificado|inss|prf|receita federal|banco central|bacen)\b"
AREAS = [
    ("Policial", r"polícia|guarda|bombeiro|soldado|pmerj|pmmg|\bpm\b|pm-|penal|delegado|perito"),
    ("Educação", r"professor|docente|magistério|educação|escola|seduc"),
    ("Saúde", r"saúde|médic|enfermei|hospital|residência|fiocruz"),
    ("Contábil", r"contador|contábil|contabil|auditor|tribunal de contas|tce|tcm|controle externo|controlador|controle interno"),
    ("Financeiro", r"banco|bacen|caixa econ|bndes|sefaz|fazenda|fiscal|tribut|financ|economist|previd|receita|ibge|ipea|cvm|susep|tesouro"),
    ("Administrativo", r"administrativ|analista|assistente|tribunal|tj-|cnu|nacional unificado|secretaria|seplag"),
]
OUTROS_RE = r"polícia|\bp[mc]\b|guarda|bombeiro|soldado|delegado|perito|professor|docente|magistério|médic|enfermei|psicólog|agente comunit"
PROVAVEL_RE = r"economist|econômic|auditor|controle externo|regula|tce|tcm|bndes|bacen|banco central|cnu|nacional unificado|receita federal|sefaz|fazenda|ibge|ipea|cvm|susep|tesouro|planejamento|gestão pública"
ENCERRADO_RE = r"encerrad|encerram|encerra hoje|último dia|gabarito|resultado|convoca|nomeia|nomeação|homologa|lista de espera|aprovados|classificação final|prova objetiva"
PREVISTO_RE = r"previst|iminente|autoriz|banca (definida|contratada)|comissão|solicit|anunciad|expectativa|em estudo|orçament|pode sair|deve sair|em preparação|inscrições abrem|abrem em|edital em (janeiro|fevereiro|março|abril|maio|junho)"
ABERTO_RE = r"abre (concurso|inscri|\d+ vagas|vagas|seleção|processo)|abertas? (as )?inscri|inscrições (abertas|até)|inscrição aberta|edital (publicado|aberto|divulgado)|saiu o edital|sai edital|edital[^.]{0,25}\bsai(u)?\b|inscreva-se|oferece \d+ vagas"
RELEV_RE = r"concurso|edital|vagas|cnu|inscri|seleção|processo seletivo"
STOP = set("concurso concursos edital editais vagas vaga para com das dos uma abre abrem saiu sai prefeitura câmara camara público publico novo nova veja confira mais até inscrições inscrição oferece tem pode".split())


def toks(title):
    return {w.rstrip("s") for w in re.findall(r"[a-zà-ú0-9]+", title.lower()) if len(w) > 2 and w not in STOP}


def dedupe(rows):
    out = []
    for r in sorted(rows, key=lambda x: x["published"], reverse=True):
        tk = toks(r["title"])
        for o in out:
            if o["uf"] == r["uf"] and tk and o["_t"] and len(tk & o["_t"]) / len(tk | o["_t"]) >= 0.5:
                o["dups"] = o.get("dups", 1) + 1
                for k in ("vagas", "salario", "insc_ate"):
                    if o[k] is None and r[k] is not None:
                        o[k] = r[k]
                break
        else:
            r["_t"] = tk
            out.append(r)
    for o in out:
        o.pop("_t", None)
    return out


def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (radar-concursos)"})
    with urllib.request.urlopen(req, timeout=25) as r:
        return r.read()


def parse_deadline(t, pub):
    m = re.search(r"at[ée] (?:o dia |dia )?(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?", t)
    d = mo = y = None
    if m:
        d, mo, y = int(m[1]), int(m[2]), m[3]
    else:
        m = re.search(r"at[ée] (?:o dia |dia )?(\d{1,2}) de (\w+)(?: de (\d{4}))?", t)
        if m and m[2] in MESES:
            d, mo, y = int(m[1]), MESES[m[2]], m[3]
    if d is None:
        return None
    y = int(y) + (2000 if y and len(y) == 2 else 0) if y else pub.year
    try:
        dt = datetime(y, mo, d, tzinfo=timezone.utc)
    except ValueError:
        return None
    if not m or not m.lastindex or (m.lastindex < 3 or not m[3]):
        if dt < pub - timedelta(days=30):
            dt = dt.replace(year=dt.year + 1)
    return dt.date().isoformat()


def parse_salary(t):
    vals = []
    for num, mil in re.findall(r"R\$\s?([\d\.]+(?:,\d{1,2})?)(\s?mil)?", t):
        try:
            v = float(num.replace(".", "").replace(",", "."))
        except ValueError:
            continue
        vals.append(v * 1000 if mil else v)
    return max(vals) if vals else None


def enrich(title, desc, link, source, pub):
    t = (title + " " + desc).lower()
    if len(title) < 15 or not re.search(RELEV_RE, t):
        return None
    ufs = [k for k, rx in UF_RE.items() if re.search(rx, t)]
    if not ufs and re.search(NAC_RE, t):
        ufs = ["BR"]
    if not ufs:
        return None
    area = next((n for n, rx in AREAS if re.search(rx, t)), "Diversos")
    sup, med = "superior" in t, bool(re.search(r"médio|técnico", t))
    nivel = "Médio e superior" if sup and med else "Superior" if sup else "Médio/técnico" if med else "n/d"
    if re.search(r"economist|econômic", t):
        fit = "provável"
    elif re.search(OUTROS_RE, t):
        fit = "outros"
    elif re.search(PROVAVEL_RE, t):
        fit = "provável"
    else:
        fit = "verificar"
    status = ("encerrado" if re.search(ENCERRADO_RE, t) else "previsto" if re.search(PREVISTO_RE, t)
              else "aberto" if re.search(ABERTO_RE, t) else "noticia")
    prazo = parse_deadline(t, pub)
    if status == "noticia" and prazo and prazo >= pub.date().isoformat():
        status = "aberto"
    v = re.search(r"([\d\.]+)\s+vagas", t)
    base = re.sub(r"\s+-\s+[^-]+$", "", title).lower()
    return {
        "id": hashlib.md5(re.sub(r"[^a-z0-9]", "", base)[:70].encode()).hexdigest()[:12],
        "title": re.sub(r"\s+-\s+[^-]+$", "", title), "link": link, "source": source,
        "published": pub.isoformat(), "uf": "/".join(ufs), "area": area, "nivel": nivel,
        "status": status, "vagas": v[1] if v else None, "salario": parse_salary(title + " " + desc),
        "insc_ate": prazo,
        "discursiva": True if re.search(r"discursiva", t) else None,
        "redacao": True if re.search(r"redação", t) else None,
        "cnu": bool(re.search(r"\bcnu\b|nacional unificado", t)), "fit": fit,
    }


def parse_feed(xml_bytes):
    out = []
    for it in ET.fromstring(xml_bytes).iter("item"):
        title = html.unescape(it.findtext("title") or "")
        desc = re.sub(r"<[^>]+>", " ", html.unescape(it.findtext("description") or ""))
        src = it.findtext("source") or ""
        try:
            pub = parsedate_to_datetime(it.findtext("pubDate"))
        except Exception:
            continue
        if pub.tzinfo is None:
            pub = pub.replace(tzinfo=timezone.utc)
        row = enrich(title, desc, it.findtext("link") or "", src, pub)
        if row:
            out.append(row)
    return out


def main():
    items = {}
    if OUT.exists():
        try:
            old = json.loads(OUT.read_text("utf-8"))
            if old.get("version") == VERSION:
                items = {r["id"]: r for r in old["items"]}
        except Exception as e:
            print("aviso: não consegui ler o histórico:", e)
    ok = 0
    for q in QUERIES:
        url = "https://news.google.com/rss/search?" + urllib.parse.urlencode(
            {"q": q + " when:30d", "hl": "pt-BR", "gl": "BR", "ceid": "BR:pt-419"})
        try:
            for r in parse_feed(fetch(url)):
                items[r["id"]] = r
            ok += 1
        except Exception as e:
            print(f"falha na consulta '{q}': {e}")
    if ok == 0:
        sys.exit("nenhuma fonte respondeu; mantendo os dados anteriores")
    cut = (datetime.now(timezone.utc) - timedelta(days=KEEP_DAYS)).isoformat()
    rows = sorted((r for r in items.values() if r["published"] >= cut), key=lambda r: r["published"], reverse=True)
    rows = dedupe(rows)
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(json.dumps({"version": VERSION, "updated": datetime.now(timezone.utc).isoformat(), "items": rows}, ensure_ascii=False, indent=1), "utf-8")
    print(f"{len(rows)} itens gravados ({ok}/{len(QUERIES)} consultas ok)")


if __name__ == "__main__":
    main()
