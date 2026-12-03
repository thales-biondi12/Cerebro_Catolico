"""Recuperação local de estudos e anexos para preparação de pregações."""
import hashlib
import os
import re
from datetime import datetime
from urllib.request import Request, urlopen

try:
    from pypdf import PdfReader
except ImportError:
    PdfReader = None

def _tokens(text):
    return set(re.findall(r"[\wÀ-ÿ]{3,}", (text or "").lower()))

def _score(theme, study, text=""):
    q = _tokens(theme)
    return (len(q & _tokens(study.get("titulo"))) * 12 +
            len(q & _tokens(" ".join(study.get("tags", [])))) * 8 +
            len(q & _tokens(" ".join([study.get("categoria", ""), study.get("resumo", "")]))) * 4 +
            len(q & _tokens(text)))

def _compact_text(text, limit=1800):
    """Preserva início, desenvolvimento e conclusão sem enviar o texto integral."""
    text = re.sub(r"\s+", " ", text or "").strip()
    if len(text) <= limit:
        return text
    third = max(350, limit // 3)
    return text[:third] + " [...] " + text[len(text)//2-third//2:len(text)//2+third//2] + " [...] " + text[-third:]

def _extract_pdf(path):
    if not PdfReader:
        return [], "pypdf não está instalado; o PDF não foi lido."
    try:
        pages = []
        for number, page in enumerate(PdfReader(path).pages, 1):
            text = (page.extract_text() or "").strip()
            if text:
                pages.append({"pagina": number, "texto": text})
        return pages, None if pages else "O PDF não possui texto extraível."
    except Exception as exc:
        return [], f"Não foi possível ler o PDF: {exc}"

def _attachment_pages(study, attachment, collection):
    path = attachment.get("caminho")
    if not path or not os.path.isfile(path):
        return [], "Arquivo não encontrado no armazenamento local."
    stat = os.stat(path)
    fingerprint = hashlib.sha256(f"{path}:{stat.st_size}:{stat.st_mtime_ns}".encode()).hexdigest()
    cached = attachment.get("texto_extraido")
    if cached and attachment.get("hash_texto") == fingerprint:
        return cached, None
    if not path.lower().endswith(".pdf"):
        return [], "Formato não PDF; texto não extraído automaticamente."
    pages, error = _extract_pdf(path)
    if not error:
        collection.update_one({"_id": study["_id"], "arquivos.nome": attachment.get("nome")}, {"$set": {
            "arquivos.$.texto_extraido": pages, "arquivos.$.hash_texto": fingerprint,
            "arquivos.$.extraido_em": datetime.utcnow()}})
    return pages, error

def retrieve_context(collection, theme, selected_ids=None, max_studies=8):
    selected = {str(x) for x in (selected_ids or [])}
    ranked = []
    for study in collection.find({}):
        score = _score(theme, study, study.get("conteudo", ""))
        if str(study.get("_id")) in selected: score += 30
        if study.get("consulta_ia"): score += 10
        if score or str(study.get("_id")) in selected: ranked.append((score, study))
    ranked.sort(key=lambda x: x[0], reverse=True)
    context, sources, warnings = [], [], []
    for score, study in ranked[:max_studies]:
        sid = str(study["_id"])
        base = "\n".join(filter(None, [study.get("titulo"), study.get("resumo"), study.get("conteudo")]))
        if base:
            refs = "; ".join(study.get("referencias", []))
            context.append(f"[ESTUDO | {study.get('titulo')} | categoria: {study.get('categoria','')} | citações: {refs or 'não informadas'}]\n{_compact_text(base)}")
            sources.append({"tipo": "estudo", "id": sid, "nome": study.get("titulo", ""), "score": score})
        for attachment in study.get("arquivos", []):
            pages, error = _attachment_pages(study, attachment, collection)
            if error:
                warnings.append(f"{study.get('titulo')}: {attachment.get('nome')}: {error}")
                continue
            for page in sorted(pages, key=lambda p: _score(theme, study, p["texto"]), reverse=True)[:3]:
                context.append(f"[PDF | {study.get('titulo')} | {attachment.get('nome')} | página {page['pagina']}]\n{_compact_text(page['texto'], 1200)}")
                sources.append({"tipo": "pdf", "estudo": study.get("titulo", ""), "nome": attachment.get("nome", ""), "pagina": page["pagina"], "trecho": page["texto"][:500]})
    return "\n\n".join(context), sources, warnings

def official_sources(theme):
    urls = [("Catecismo da Igreja Católica", os.getenv("CATECISMO_URL", "https://www.vatican.va/archive/cathechism_po/index_new/indice_po.html")), ("Sagrada Escritura — Vatican.va", os.getenv("BIBLIA_URL", "https://www.vatican.va/archive/bible/index_po.htm"))]
    result, warnings = [], []
    for name, url in urls:
        try:
            req = Request(url, headers={"User-Agent": "SegundoCerebroCatolico/1.0"})
            with urlopen(req, timeout=12) as response: html = response.read().decode("utf-8", errors="ignore")
            text = re.sub(r"<[^>]+>", " ", html)
            sentences = re.split(r"(?<=[.!?])\s+", re.sub(r"\s+", " ", text).strip())
            matches = [s for s in sentences if _tokens(theme) & _tokens(s)]
            result.append({"nome": name, "url": url, "trecho": _compact_text(" ".join(matches[:4]), 1600)})
        except Exception as exc: warnings.append(f"{name}: fonte não acessível ({exc})")
    return result, warnings
