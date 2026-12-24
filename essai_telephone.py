"""Joue le rôle du téléphone réglé sur ce serveur comme proxy HTTP.

    python3 essai_telephone.py 127.0.0.1:8888                  # vérifie l'activation
    python3 essai_telephone.py 127.0.0.1:8888 127.0.0.1:8889   # compare deux serveurs

Les requêtes sont imaginées d'après app.py et le README : l'essai ne prouve pas
que la vraie application PowerVision envoie les mêmes.
"""
import json
import re
import socket
import sys

HOTE = "api.exemple.invalid"  # le vrai nom d'hôte est inconnu, le serveur l'ignore
CHEMIN = "/app/api/phoneValidationLogin"  # seul chemin cité dans app.py
FORMULAIRE = b"userphone=0600000000&code=1234"


def requete(methode="POST", cible=f"http://{HOTE}{CHEMIN}", corps=FORMULAIRE,
            entetes=(), type_="application/x-www-form-urlencoded", version="1.1",
            longueur=True):
    lignes = [f"{methode} {cible} HTTP/{version}", f"Host: {HOTE}",
              "User-Agent: PowerVision/1.0", "Accept: */*",
              "Proxy-Connection: keep-alive", *entetes]
    if corps:
        lignes.append(f"Content-Type: {type_}")
        if longueur:
            lignes.append(f"Content-Length: {len(corps)}")
    return ("\r\n".join(lignes) + "\r\n\r\n").encode() + corps


# nom -> (octets envoyés, l'activation doit réussir)
CAS = {
    "activation, formulaire": (requete(), True),
    "activation, JSON": (requete(corps=b'{"userphone":"0600000000","code":"1234"}',
                                 type_="application/json"), True),
    "activation, JSON invalide": (requete(corps=b"{", type_="application/json"), True),
    "activation sans proxy": (requete(cible=CHEMIN), True),
    "activation, corps par morceaux": (requete(
        corps=b"4\r\ncode\r\n0\r\n\r\n", entetes=["Transfer-Encoding: chunked"],
        longueur=False), True),
    "activation, attente 100-continue": (requete(entetes=["Expect: 100-continue"]), True),
    "activation HTTP/1.0": (requete(version="1.0"), True),
    "activation, port 80 explicite": (requete(cible=f"http://{HOTE}:80{CHEMIN}"), True),
    "activation, paramètres d'URL": (requete(cible=f"http://{HOTE}{CHEMIN}?lang=fr&v=1%202"), True),
    "activation, chemin doublé": (requete(cible=f"http://{HOTE}//app//api/"), True),
    "activation, chemin en //": (requete(cible="//app/api/phoneValidationLogin"), True),
    "activation, en-tête non ASCII": (requete(entetes=["X-Appareil: téléphone 手机"]), True),
    "activation, gros corps (1 Mo)": (requete(corps=b"a=" + b"x" * 1_000_000), True),
    "GET racine": (requete("GET", f"http://{HOTE}/", corps=b""), True),
    "GET chemin": (requete("GET", corps=b""), True),
    "test de connexion Android": (requete(
        "GET", "http://connectivitycheck.gstatic.com/generate_204", corps=b""), True),
    # Le reste du trafic du téléphone passe aussi par le proxy
    "CONNECT (HTTPS)": (requete("CONNECT", f"{HOTE}:443", corps=b""), False),
    "HEAD": (requete("HEAD", corps=b""), False),
    "OPTIONS": (requete("OPTIONS", corps=b""), False),
    "PUT": (requete("PUT"), False),
    "TLS envoyé au port": (b"\x16\x03\x01\x00\x05hello\r\n\r\n", False),
}


def lire_reponse(flux, methode):
    """Statut, en-têtes et corps d'une réponse, sans ce qui change d'un appel à l'autre."""
    while True:
        statut = flux.readline().decode("latin-1").strip()
        entetes = {}
        while (ligne := flux.readline().decode("latin-1").strip()):
            nom, _, valeur = ligne.partition(":")
            entetes[nom.lower()] = valeur.strip()
        if " 100 " not in f"{statut} ":
            break
    if not statut:
        return "connexion fermée", {}, ""
    if not statut.startswith("HTTP/"):
        # Requête incompréhensible : page d'erreur de Python, sans statut ni en-têtes.
        # Son habillage change avec la version de Python, seul le code compte.
        return "refus sans statut", {}, "400" if b"400" in flux.read() else "autre"
    entetes.pop("date", None)
    entetes.pop("server", None)
    if "allow" in entetes:  # ordre tiré au hasard à chaque démarrage
        entetes["allow"] = ", ".join(sorted(entetes["allow"].split(", ")))
    if methode == "HEAD":
        corps = b""
    elif "content-length" in entetes:
        corps = flux.read(int(entetes["content-length"]))
    else:
        corps = flux.read()
    return statut, entetes, corps.decode("latin-1")


def jouer(adresse, envois):
    """Envoie les requêtes l'une après l'autre sur une même connexion."""
    hote, port = adresse.rsplit(":", 1)
    reponses = []
    with socket.create_connection((hote, int(port)), timeout=10) as s, s.makefile("rb") as flux:
        for envoi in envois:
            try:
                s.sendall(envoi)
                reponses.append(lire_reponse(flux, envoi.split(b" ", 1)[0].decode("latin-1")))
            except OSError as erreur:
                reponses.append((type(erreur).__name__, {}, ""))
    return reponses


def activation_reussie(reponse):
    statut, _, corps = reponse
    if not re.match(r"HTTP/1\.[01] 200 ", statut):
        return False
    try:
        recu = json.loads(corps)
        return recu["code"] == 0 and bool(recu["data"]["token"])
    except (ValueError, KeyError, TypeError):
        return False


def main(adresses):
    scenarios = {nom: ([envoi], ok) for nom, (envoi, ok) in CAS.items()}
    # Le serveur répond en HTTP/1.0 puis ferme : la seconde requête ne sert qu'à comparer
    scenarios["deux requêtes, même connexion"] = ([requete(), requete()], False)
    # Un téléphone ouvre des connexions d'avance : elles ne doivent pas bloquer les autres
    dormantes = [socket.create_connection((h, int(p)))
                 for h, p in (a.rsplit(":", 1) for a in adresses)]
    echecs = 0
    for nom, (envois, doit_activer) in scenarios.items():
        resultats = [jouer(adresse, envois) for adresse in adresses]
        rate = doit_activer and not all(activation_reussie(r) for res in resultats for r in res)
        differe = any(res != resultats[0] for res in resultats)
        echecs += rate or differe
        verdict = "ÉCHEC" if rate else "DIFFÈRE" if differe else "ok"
        print(f"{verdict:8} {nom:34} {' | '.join(r[0] for r in resultats[0])}")
        if differe:
            for adresse, res in zip(adresses, resultats):
                print(f"         {adresse} : {[(s, e, c[:200]) for s, e, c in res]}")
    for connexion in dormantes:
        connexion.close()
    print(f"{len(scenarios)} cas, {echecs} en écart")
    return 1 if echecs else 0


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    sys.exit(main(sys.argv[1:]))
