import json
import re
from datetime import datetime, timezone, timedelta
from pathlib import Path
from playwright.sync_api import sync_playwright

URL_COPILCO = "https://www.daltonseminuevos.com.mx/cdmx/copilco"
SALIDA_JSON = Path("inventario.json")

PATRONES_PROHIBIDOS = [
    r"dalton(\s+seminuevos|\s+corporativo|\s+credit|\s+automotriz|\s+financiera|\s+inmobiliaria)?",
    r"\bcopilco(\s+universidad)?\b",
    r"\bamvo\b",
    r"av\.?\s*universidad\s*2060[^\n]*",
    r"04360[^\n]*",
    r"av\.?\s*vallarta[^\n]*",
    r"\b(guadalajara|san\s+luis\s+potos[ií]|le[oó]n,?\s*gto?)\b",
    r"seminuevos@dalton\.com\.mx",
    r"(?:\+?\d{1,3}[\s\-]?)?(?:\(?\d{2,3}\)?[\s\-]?)?\d{3,4}[\s\-]?\d{4}",
]

def limpiar_texto(texto: str) -> str:
    if not texto:
        return ""
    limpio = texto
    for patron in PATRONES_PROHIBIDOS:
        limpio = re.sub(patron, " ", limpio, flags=re.IGNORECASE)
    return re.sub(r"\s{2,}", " ", limpio).strip(" ·|-/,")

def extraer_datos_extra(cuerpo_texto: str) -> dict:
    duenos = ""
    llaves = ""
    manuales = ""
    tenencias = ""

    m_duenos = re.search(r"(?:Historial de dueños|Dueños?)\s*[:\-]?\s*([^\n]+)", cuerpo_texto, re.IGNORECASE)
    if m_duenos:
        duenos = limpiar_texto(m_duenos.group(1))

    m_llaves = re.search(r"(?:Duplicado de llaves|Llaves?)\s*[:\-]?\s*(Sí|Si|No[^\n]*)", cuerpo_texto, re.IGNORECASE)
    if m_llaves:
        llaves = limpiar_texto(m_llaves.group(1))

    m_manuales = re.search(r"Manuales?\s*[:\-]?\s*(Sí|Si|No[^\n]*)", cuerpo_texto, re.IGNORECASE)
    if m_manuales:
        manuales = limpiar_texto(m_manuales.group(1))

    m_tenencia = re.search(r"(?:Tenencias?|Pagos al corriente|Factura)\s*[:\-]?\s*([^\n]+)", cuerpo_texto, re.IGNORECASE)
    if m_tenencia:
        tenencias = limpiar_texto(m_tenencia.group(1))

    return {
        "duenos": duenos or "Consultar",
        "llaves": llaves or "Consultar",
        "manuales": manuales or "Consultar",
        "tenencias_o_doc": tenencias or "Consultar",
    }

def recolectar_fotos_ext_int(page) -> list[str]:
    urls_fotos = []
    for selector in ["text=Ver todas las fotos", "[class*='gallery'] img", "img[alt*='Foto']"]:
        try:
            el = page.locator(selector).first
            if el.count() > 0:
                el.click(timeout=1500)
                page.wait_for_timeout(400)
                break
        except Exception:
            pass

    for pestana in ["Exterior", "Interior"]:
        try:
            btn = page.get_by_role("button", name=re.compile(pestana, re.IGNORECASE)).first
            if btn.count() > 0:
                btn.click(timeout=1500)
                page.wait_for_timeout(400)
        except Exception:
            pass

        imgs = page.locator("img").all()
        for img in imgs:
            src = (img.get_attribute("src") or img.get_attribute("data-src") or "").strip()
            alt = (img.get_attribute("alt") or "").lower()
            ctx = (src + " " + alt).lower()
            if not src.startswith("http"):
                continue
            if any(x in ctx for x in ["detalle", "360", "logo", "icon", "avatar", "banner", "badge"]):
                continue
            if src not in urls_fotos:
                urls_fotos.append(src)

    return urls_fotos 
def ejecutar():
    inventario_anterior = {}
    if SALIDA_JSON.exists():
        try:
            prev = json.loads(SALIDA_JSON.read_text(encoding="utf-8"))
            for item in prev:
                if item.get("id"):
                    inventario_anterior[item["id"]] = item
        except Exception:
            pass

    resultados = []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1280, "height": 900})
        page.goto(URL_COPILCO, wait_until="networkidle", timeout=60000)
        page.wait_for_timeout(2500)

        enlaces_raw = page.eval_on_selector_all(
            "a[href*='/autos/']",
            """els => els.map(a => {
                const card = a.closest('article, [class*="card"], [class*="item"], li, div') || a.parentElement;
                const cardText = (card ? card.innerText : a.innerText || '');
                return {
                    href: a.href,
                    cardText: cardText
                };
            })"""
        )

        unidades_objetivo = {}
        for item in enlaces_raw:
            href = (item.get("href") or "").split("?")[0]
            texto_tarjeta = item.get("cardText") or ""
            if "/autos/" not in href:
                continue
            if re.search(r"\bapartado\b", texto_tarjeta, re.IGNORECASE):
                continue
            m_id = re.search(r"-(\d+)$", href)
            uid = m_id.group(1) if m_id else href.rstrip("/").split("/")[-1]
            if uid not in unidades_objetivo:
                unidades_objetivo[uid] = href

        for uid, url_auto in unidades_objetivo.items():
            try:
                page.goto(url_auto, wait_until="networkidle", timeout=45000)
                page.wait_for_timeout(1200)
                cuerpo = page.inner_text("body")

                if re.search(r"\bapartado\b", cuerpo, re.IGNORECASE):
                    continue

                titulo = limpiar_texto(page.locator("h1").first.inner_text() if page.locator("h1").count() else uid)
                m_precio = re.search(r"\$\s*([\d,]{5,})", cuerpo)
                precio = int(m_precio.group(1).replace(",", "")) if m_precio else 0

                m_km = re.search(r"([\d,]+)\s*km", cuerpo, re.IGNORECASE)
                km = int(m_km.group(1).replace(",", "")) if m_km else 0

                m_anio = re.search(r"\b(201\d|202\d)\b", titulo)
                anio = int(m_anio.group(1)) if m_anio else 0

                previo = inventario_anterior.get(uid)
                if previo and previo.get("precio") == precio and previo.get("km") == km and previo.get("fotos"):
                    previo["titulo"] = limpiar_texto(titulo or previo.get("titulo", ""))
                    previo["ficha"] = extraer_datos_extra(cuerpo)
                    previo["actualizado"] = datetime.now(timezone(timedelta(hours=-6))).strftime("%Y-%m-%d")
                    resultados.append(previo)
                    continue

                fotos = recolectar_fotos_ext_int(page)
                extras = extraer_datos_extra(cuerpo)

                resultados.append({
                    "id": uid,
                    "titulo": titulo,
                    "anio": anio,
                    "precio": precio,
                    "km": km,
                    "fotos": fotos,
                    "ficha": extras,
                    "actualizado": datetime.now(timezone(timedelta(hours=-6))).strftime("%Y-%m-%d"),
                })
            except Exception as err:
                print(f"Error en unidad {uid}: {err}")

        browser.close()

    SALIDA_JSON.write_text(json.dumps(resultados, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Unidades disponibles guardadas en Copilco: {len(resultados)}")

if __name__ == "__main__":
    ejecutar()
