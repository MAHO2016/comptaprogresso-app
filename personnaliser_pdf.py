#!/usr/bin/env python3
"""
Personnalise et verrouille un PDF ComptaProgresso pour un acheteur donné.

Usage :
    python3 personnaliser_pdf.py "Source.pdf" "Nom Prénom" "email@exemple.com"

Produit : Source_protege_<nom>.pdf

Protection appliquée (dans cet ordre) :
  1. Filigrane diagonal (nom, email de contact, mention "Livre gratuit à ne
     pas vendre", date) + encadré de bas de page (nom, email, mention légale)
  2. Transformation de chaque page en IMAGE (aucun texte réel ne subsiste dans le
     fichier final) : sur un lecteur qui ignore les permissions PDF (fréquent sur
     mobile), il n'y a alors rien à sélectionner ni à copier, puisqu'il n'y a plus
     de texte du tout dans le document.
  3. Chiffrement AES-256 : lecture et impression libres, copie/modification/
     extraction bloquées pour les lecteurs qui respectent les permissions.

Limite à connaître, honnêtement : une capture d'écran ou une photo de l'écran
reste toujours possible, pour n'importe quel contenu affiché sur n'importe quel
support. Aucune protection logicielle ne peut empêcher cela. Ce script supprime
en revanche la copie "en un clic" du texte, qui est la fuite la plus fréquente.
"""

import sys
import io
import unicodedata
from datetime import date

import fitz  # PyMuPDF
from reportlab.pdfgen import canvas
from reportlab.lib.colors import Color, black
from pypdf import PdfReader, PdfWriter
from pypdf.constants import UserAccessPermissions as U

OWNER_PASSWORD = "@ComptaProgresso2025@"
RASTER_DPI = 200  # bon compromis lisibilité / poids du fichier

# Mention imprimée dans le filigrane de chaque page, pour rappeler que le
# document est gratuit et ne doit pas être revendu.
MENTION_GRATUIT = "LIVRE GRATUIT — À NE PAS VENDRE"


def slugify(text):
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return "_".join(text.split()).replace("/", "-")


def _wrap_to_fit(c, text, font_name, font_size, max_width):
    """Découpe `text` en lignes qui tiennent chacune dans max_width, à font_size donné."""
    words = text.split()
    lines = []
    current = ""
    for word in words:
        candidate = f"{current} {word}".strip()
        if c.stringWidth(candidate, font_name, font_size) <= max_width:
            current = candidate
        else:
            if current:
                lines.append(current)
            current = word
    if current:
        lines.append(current)
    return lines


def _fit_footer_lines(c, line1, line2, max_width, start_size=7.5, min_size=5.5, max_lines=4):
    """Réduit la police jusqu'à ce que les deux lignes (line1 en Helvetica normal,
    line2 en Helvetica-Bold) tiennent chacune dans max_width, sur au plus
    `max_lines` lignes au total. Retourne (font_size, [(texte, gras?), ...])."""
    size = start_size
    while size >= min_size:
        wrapped1 = _wrap_to_fit(c, line1, "Helvetica", size, max_width)
        wrapped2 = _wrap_to_fit(c, line2, "Helvetica-Bold", size, max_width)
        if len(wrapped1) + len(wrapped2) <= max_lines:
            return size, [(t, False) for t in wrapped1] + [(t, True) for t in wrapped2]
        size -= 0.25
    wrapped1 = _wrap_to_fit(c, line1, "Helvetica", min_size, max_width)
    wrapped2 = _wrap_to_fit(c, line2, "Helvetica-Bold", min_size, max_width)
    return min_size, [(t, False) for t in wrapped1] + [(t, True) for t in wrapped2]


def make_overlay(width, height, wm_line1, wm_line2, wm_mention, footer_line1, footer_line2):
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(width, height))

    # Filigrane diagonal — 3 lignes répétées : nom/contact, mention "gratuit,
    # à ne pas vendre" (en évidence), puis "copie personnelle + date".
    c.saveState()
    c.translate(width / 2, height / 2)
    c.rotate(45)
    c.setFillColor(Color(0.10, 0.24, 0.54, alpha=0.14))
    step_y = 110
    for i in range(-7, 8):
        y = i * step_y
        c.setFont("Helvetica-Bold", 20)
        c.drawCentredString(0, y + 26, wm_line1)
        c.setFont("Helvetica-Bold", 15)
        c.drawCentredString(0, y + 4, wm_mention)
        c.setFont("Helvetica", 13)
        c.drawCentredString(0, y - 16, wm_line2)
    c.restoreState()

    # Encadré de bas de page, centré, plus étroit que la page (ne touche pas la pagination)
    box_bottom = 18
    box_width = width * 0.68
    box_x = (width - box_width) / 2
    text_max_width = box_width - 16  # petite marge intérieure

    font_size, lignes = _fit_footer_lines(c, footer_line1, footer_line2, text_max_width)
    line_height = font_size + 3
    padding_v = 10
    box_height = max(28, line_height * len(lignes) + padding_v)

    c.saveState()
    c.setStrokeColor(black)
    c.setLineWidth(0.75)
    c.rect(box_x, box_bottom, box_width, box_height, stroke=1, fill=0)
    c.setFillColor(black)
    # On dessine les lignes du haut vers le bas, centrées dans l'encadré ;
    # la ligne 1 (mention légale) en Helvetica normal, la ligne 2 (nom/email
    # de l'acheteur) en Helvetica-Bold — comme sur le modèle validé.
    top_y = box_bottom + box_height - (padding_v / 2) - font_size
    for i, (texte, gras) in enumerate(lignes):
        c.setFont("Helvetica-Bold" if gras else "Helvetica", font_size)
        c.drawCentredString(width / 2, top_y - i * line_height, texte)
    c.restoreState()

    c.save()
    buf.seek(0)
    return PdfReader(buf).pages[0]


def ajouter_filigrane(source_path, nom_acheteur, email_acheteur):
    """Retourne les octets d'un PDF intermédiaire (encore vectoriel) avec filigrane + encadré."""
    reader = PdfReader(source_path)
    writer = PdfWriter()

    today = date.today().strftime("%d/%m/%Y")
    # Le nom de l'acheteur reste personnalisé (traçabilité) ; l'email affiché
    # dans le filigrane est l'email de contact ComptaProgresso, pas celui de
    # l'acheteur.
    wm_line1 = f"{nom_acheteur} — comptaprogresso@gmail.com"
    wm_line2 = f"Copie personnelle — ComptaProgresso — {today}"
    wm_mention = MENTION_GRATUIT

    # Pied de page personnalisé par acheteur (nom + email de l'acheteur),
    # 2e ligne en gras — conforme au modèle validé.
    footer_line1 = (f"Document réservé à {nom_acheteur}. "
                     "Toute reproduction sans autorisation écrite est interdite.")
    footer_line2 = f"{nom_acheteur} – {email_acheteur}"

    for page in reader.pages:
        w = float(page.mediabox.width)
        h = float(page.mediabox.height)
        overlay = make_overlay(w, h, wm_line1, wm_line2, wm_mention, footer_line1, footer_line2)
        page.merge_page(overlay)
        writer.add_page(page)

    buf = io.BytesIO()
    writer.write(buf)
    buf.seek(0)
    return buf.read()


def rasteriser_en_pdf(pdf_bytes, dpi=RASTER_DPI, jpeg_quality=78):
    """Convertit chaque page d'un PDF en image JPEG compressée, puis reconstruit un PDF sans texte."""
    src = fitz.open(stream=pdf_bytes, filetype="pdf")
    out = fitz.open()  # nouveau document vide

    zoom = dpi / 72.0
    mat = fitz.Matrix(zoom, zoom)

    for page in src:
        pix = page.get_pixmap(matrix=mat, colorspace=fitz.csRGB, alpha=False)
        jpeg_bytes = pix.tobytes("jpeg", jpg_quality=jpeg_quality)  # compression réelle
        img_page = out.new_page(width=page.rect.width, height=page.rect.height)
        img_page.insert_image(img_page.rect, stream=jpeg_bytes)

    result = out.tobytes(deflate=True, garbage=4)
    src.close()
    out.close()
    return result


# Gmail refuse les pièces jointes de plus de 25 Mo (une fois encodées, ce qui
# gonfle la taille réelle d'environ 37 %). On vise donc une marge de sécurité
# confortable sous ce seuil pour le fichier chiffré final.
TAILLE_MAX_EMAIL = 18 * 1024 * 1024  # ~18 Mo bruts => ~24,7 Mo encodés

# Paliers de qualité, du meilleur (identique au réglage historique) au plus
# compressé, essayés dans l'ordre jusqu'à obtenir un fichier assez léger.
PALIERS_QUALITE = [
    (RASTER_DPI, 78),
    (170, 70),
    (150, 65),
    (130, 60),
    (110, 55),
    (95, 50),
]


def rasteriser_avec_taille_max(pdf_bytes, taille_max_octets=TAILLE_MAX_EMAIL):
    """Comme rasteriser_en_pdf, mais réduit automatiquement la résolution et
    la compression JPEG, palier par palier, jusqu'à ce que le résultat tienne
    sous `taille_max_octets` — pour garantir que l'exemplaire final reste
    envoyable par email. Ne dégrade la qualité que si c'est nécessaire :
    le premier palier est identique au réglage standard du script."""
    dernier_resultat = None
    for dpi, qualite in PALIERS_QUALITE:
        dernier_resultat = rasteriser_en_pdf(pdf_bytes, dpi=dpi, jpeg_quality=qualite)
        if len(dernier_resultat) <= taille_max_octets:
            return dernier_resultat
    # Même le palier le plus compressé dépasse la limite (document très
    # volumineux) : on renvoie quand même le résultat le plus léger obtenu,
    # l'appelant reste libre de prévenir l'utilisateur si besoin.
    return dernier_resultat


def chiffrer(pdf_bytes, output_path):
    reader = PdfReader(io.BytesIO(pdf_bytes))
    writer = PdfWriter()
    for page in reader.pages:
        writer.add_page(page)

    permissions = U.PRINT | U.PRINT_TO_REPRESENTATION

    writer.encrypt(
        user_password="",
        owner_password=OWNER_PASSWORD,
        permissions_flag=permissions,
        algorithm="AES-256",
    )

    with open(output_path, "wb") as f:
        writer.write(f)


def personnaliser(source_path, nom_acheteur, email_acheteur):
    intermediaire = ajouter_filigrane(source_path, nom_acheteur, email_acheteur)
    rasterise = rasteriser_en_pdf(intermediaire)
    out_name = source_path.rsplit(".", 1)[0] + f"_protege_{slugify(nom_acheteur)}.pdf"
    chiffrer(rasterise, out_name)
    return out_name


if __name__ == "__main__":
    if len(sys.argv) != 4:
        print("Usage : python3 personnaliser_pdf.py <source.pdf> \"Nom Prénom\" \"email@exemple.com\"")
        sys.exit(1)
    out = personnaliser(sys.argv[1], sys.argv[2], sys.argv[3])
    print("Fichier généré :", out)
