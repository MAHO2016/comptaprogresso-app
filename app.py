#!/usr/bin/env python3
"""
Plateforme ComptaProgresso — génération et envoi automatique des exemplaires.

Formulaire mobile (accès protégé par mot de passe) :
  1. On choisit la fiche achetée dans une liste déroulante (un fichier PDF
     par titre, déposé dans le dossier `livres/`).
  2. On saisit prénom, nom et email du client.
  3. Un clic sur "Générer et envoyer" :
       - crée l'exemplaire protégé (même moteur que personnaliser_pdf.py :
         filigrane, cadre légal, rasterisation, chiffrement AES-256) ;
       - propose une copie en téléchargement pour ComptaProgresso ;
       - envoie automatiquement le PDF par email au client ;
       - enregistre la génération (titre, nom, email) dans un Google Sheet
         de suivi, pour connaître à tout moment le nombre d'exemplaires
         générés et qui en a bénéficié.

Pour ajouter un nouveau titre : déposer un nouveau fichier PDF dans le
dossier `livres/` (via GitHub). Aucune modification de code nécessaire.

Suivi des exemplaires (optionnel) :
  Ajouter dans les secrets Streamlit une clé `STATS_APPS_SCRIPT_URL` pointant
  vers l'URL /exec d'un Google Apps Script déployé (voir
  AppsScript-suivi-exemplaires.gs fourni séparément). Sans cette clé,
  l'application fonctionne normalement mais n'enregistre ni n'affiche
  aucune statistique.
"""

import glob
import io
import json
import os
import smtplib
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from email.message import EmailMessage
from typing import Optional

import streamlit as st

import personnaliser_pdf as ppdf

LIVRES_DIR = os.path.join(os.path.dirname(__file__), "livres")

st.set_page_config(page_title="ComptaProgresso — Générateur d'exemplaires", page_icon="📚")


# --------------------------------------------------------------------------
# Accès protégé par mot de passe
# --------------------------------------------------------------------------
def verifier_mot_de_passe() -> bool:
    if st.session_state.get("authentifie"):
        return True

    st.title("🔒 Accès réservé")
    st.write("Cette page est réservée à ComptaProgresso.")
    mdp = st.text_input("Mot de passe", type="password")
    valider = st.button("Entrer")

    if valider:
        mot_de_passe_attendu = st.secrets.get("APP_PASSWORD")
        if mot_de_passe_attendu and mdp == mot_de_passe_attendu:
            st.session_state["authentifie"] = True
            st.rerun()
        else:
            st.error("Mot de passe incorrect.")
    return False


# --------------------------------------------------------------------------
# Liste des fiches disponibles (une par fichier PDF dans livres/)
# --------------------------------------------------------------------------
def liste_fiches() -> dict:
    fichiers = sorted(glob.glob(os.path.join(LIVRES_DIR, "*.pdf")))
    fiches = {}
    for chemin in fichiers:
        titre_affiche = os.path.splitext(os.path.basename(chemin))[0].replace("_", " ")
        fiches[titre_affiche] = chemin
    return fiches


# --------------------------------------------------------------------------
# Génération du PDF protégé (réutilise le moteur de personnaliser_pdf.py)
# --------------------------------------------------------------------------
def generer_pdf_protege(source_path: str, nom_complet: str, email_client: str) -> bytes:
    intermediaire = ppdf.ajouter_filigrane(source_path, nom_complet, email_client)
    # Version adaptative : réduit automatiquement la qualité si besoin pour
    # que le fichier final reste envoyable par email (limite Gmail : 25 Mo).
    rasterise = ppdf.rasteriser_avec_taille_max(intermediaire)

    # ppdf.chiffrer() écrit sur disque : on passe par un fichier temporaire
    # puis on relit les octets, pour rester en mémoire côté application.
    with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tmp:
        tmp_path = tmp.name
    try:
        ppdf.chiffrer(rasterise, tmp_path)
        with open(tmp_path, "rb") as f:
            return f.read()
    finally:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)


# --------------------------------------------------------------------------
# Envoi automatique par email (Gmail)
# --------------------------------------------------------------------------
def envoyer_par_email(destinataire: str, nom_complet: str, titre: str,
                       pdf_bytes: bytes, nom_fichier: str) -> None:
    expediteur = st.secrets["GMAIL_ADDRESS"]
    mot_de_passe_app = st.secrets["GMAIL_APP_PASSWORD"]

    msg = EmailMessage()
    msg["Subject"] = f"Votre exemplaire personnalisé — {titre}"
    msg["From"] = expediteur
    msg["To"] = destinataire
    msg.set_content(
        f"Bonjour {nom_complet},\n\n"
        f"Merci pour votre achat ! Vous trouverez en pièce jointe votre exemplaire "
        f"personnalisé de « {titre} ».\n\n"
        "Ce fichier est réservé à votre usage personnel : toute reproduction ou "
        "diffusion sans autorisation écrite est interdite.\n\n"
        "Bonne lecture et bonne réussite dans vos révisions !\n\n"
        "L'équipe ComptaProgresso\n"
        "+229 01 47 96 95 77\n"
        "comptaprogresso@gmail.com"
    )
    msg.add_attachment(pdf_bytes, maintype="application", subtype="pdf", filename=nom_fichier)

    with smtplib.SMTP_SSL("smtp.gmail.com", 465) as smtp:
        smtp.login(expediteur, mot_de_passe_app)
        smtp.send_message(msg)


# --------------------------------------------------------------------------
# Suivi des exemplaires générés (Google Sheet via Apps Script — optionnel)
# --------------------------------------------------------------------------
def enregistrer_generation(titre: str, nom_complet: str, email_client: str) -> None:
    """Envoie un événement 'exemplaire généré' au Google Sheet de suivi.
    Ne lève jamais d'exception : un souci réseau ou de configuration ne doit
    jamais empêcher le client de recevoir son livre."""
    url = st.secrets.get("STATS_APPS_SCRIPT_URL")
    if not url:
        return
    try:
        data = urllib.parse.urlencode({
            "titre": titre,
            "nom": nom_complet,
            "email": email_client,
        }).encode("utf-8")
        req = urllib.request.Request(url, data=data, method="POST")
        urllib.request.urlopen(req, timeout=8)
    except Exception:
        pass  # silencieux : le suivi est secondaire, jamais bloquant


def recuperer_statistiques() -> Optional[dict]:
    """Interroge le Google Sheet de suivi et renvoie les statistiques
    agrégées, ou None si le suivi n'est pas configuré ou indisponible."""
    url = st.secrets.get("STATS_APPS_SCRIPT_URL")
    if not url:
        return None
    try:
        with urllib.request.urlopen(url, timeout=8) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception:
        return None


def afficher_statistiques() -> None:
    st.divider()
    with st.expander("📊 Statistiques des exemplaires générés"):
        stats = recuperer_statistiques()
        if stats is None:
            st.info(
                "Le suivi des exemplaires n'est pas encore configuré. "
                "Ajoute la clé `STATS_APPS_SCRIPT_URL` dans les secrets de "
                "l'application pour activer cette section."
            )
            return

        col1, col2 = st.columns(2)
        col1.metric("Exemplaires générés", stats.get("total", 0))
        col2.metric("Bénéficiaires uniques", stats.get("beneficiaires_uniques", 0))

        par_titre = stats.get("par_titre", {})
        if par_titre:
            st.write("Répartition par titre :")
            lignes = [
                {"Titre": titre, "Exemplaires générés": count}
                for titre, count in sorted(par_titre.items(), key=lambda x: -x[1])
            ]
            st.table(lignes)


# --------------------------------------------------------------------------
# Application
# --------------------------------------------------------------------------
def main():
    if not verifier_mot_de_passe():
        return

    st.title("📚 Générer un exemplaire personnalisé")

    fiches = liste_fiches()
    if not fiches:
        st.warning(
            "Aucune fiche disponible pour le moment. Dépose un fichier PDF dans le "
            "dossier `livres/` du dépôt GitHub, puis recharge cette page."
        )
        afficher_statistiques()
        return

    with st.form("formulaire_commande", clear_on_submit=False):
        col1, col2 = st.columns(2)
        with col1:
            prenom = st.text_input("Prénom(s) du client")
        with col2:
            nom = st.text_input("Nom du client")
        email_client = st.text_input("Email du client")
        titre = st.selectbox("Fiche achetée", list(fiches.keys()))
        envoyer = st.form_submit_button("Générer et envoyer", use_container_width=True)

    if not envoyer:
        afficher_statistiques()
        return

    if not (prenom.strip() and nom.strip() and email_client.strip() and titre):
        st.error("Merci de remplir tous les champs avant de valider.")
        afficher_statistiques()
        return

    if "@" not in email_client:
        st.error("L'adresse email du client ne semble pas valide.")
        afficher_statistiques()
        return

    nom_complet = f"{prenom.strip()} {nom.strip()}"
    source_path = fiches[titre]

    with st.spinner("Génération de l'exemplaire protégé (peut prendre quelques dizaines de secondes)..."):
        try:
            pdf_bytes = generer_pdf_protege(source_path, nom_complet, email_client.strip())
        except Exception as e:
            st.error(f"Erreur lors de la génération du PDF : {e}")
            afficher_statistiques()
            return

    # L'exemplaire est généré avec succès à ce stade : on l'enregistre dans
    # le suivi, indépendamment du résultat de l'envoi email qui suit.
    enregistrer_generation(titre, nom_complet, email_client.strip())

    nom_fichier = f"{ppdf.slugify(titre)}_{ppdf.slugify(nom_complet)}.pdf"
    st.success("Exemplaire généré avec succès.")

    st.download_button(
        "⬇️ Télécharger une copie pour toi",
        data=pdf_bytes,
        file_name=nom_fichier,
        mime="application/pdf",
        use_container_width=True,
    )

    if len(pdf_bytes) > ppdf.TAILLE_MAX_EMAIL:
        taille_mo = len(pdf_bytes) / (1024 * 1024)
        st.warning(
            f"⚠️ Ce document reste volumineux même compressé au maximum ({taille_mo:.1f} Mo) "
            "et risque d'être refusé par Gmail. Tu peux quand même tenter l'envoi automatique "
            "ci-dessous, ou transférer le fichier téléchargé via un lien WhatsApp/Drive."
        )

    with st.spinner(f"Envoi automatique par email à {email_client}..."):
        try:
            envoyer_par_email(email_client.strip(), nom_complet, titre, pdf_bytes, nom_fichier)
            st.success(f"✅ Email envoyé automatiquement à {email_client}.")
        except Exception as e:
            st.error(
                f"⚠️ L'email n'a pas pu être envoyé automatiquement ({e}). "
                "Le fichier reste disponible ci-dessus : tu peux l'envoyer toi-même en attendant."
            )

    afficher_statistiques()


if __name__ == "__main__":
    main()
