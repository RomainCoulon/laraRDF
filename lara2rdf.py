import requests
import sys
from rdflib import Graph, Literal, BNode, Namespace, RDF, RDFS, XSD, OWL

# =============================================================================
# 1. CONFIGURATION & STANDARDS (Le "Cerveau" Sémantique)
# =============================================================================

# -- Namespaces Standards --
# Pour identifier les nucléides (Format de votre collègue)
NUCL = Namespace("https://si-digital-framework.org/nuclides/") 
# Pour la classification (Nuclide, etc.)
SC   = Namespace("https://si-digital-framework.org/kcdb-sc#")
# Pour les propriétés encyclopédiques (Demi-vie, Energie, %...)
DBO  = Namespace("http://dbpedia.org/ontology/")
# Pour les processus scientifiques (A pour produit, A pour résultat...)
SIO  = Namespace("http://semanticscience.org/resource/")
# Pour les Particules (Chimie/Physique - La référence mondiale)
CHEBI = Namespace("http://purl.obolibrary.org/obo/CHEBI_")
# Pour les Processus (Désintégration - Wikidata)
WD    = Namespace("http://www.wikidata.org/entity/")

# -- Mapping : Traduction LARA (Texte) -> Web Sémantique (URI) --
# Clé = Code LARA  --->  Valeur = (URI du Processus, URI de la Particule produite)
LARA_MAPPING = {
    # Alpha : Désintégration Alpha (WD) -> Noyau Hélium (ChEBI)
    "a":   (WD.Q179856, CHEBI['30211']),
    
    # Gamma : Transition Isomérique (WD) -> Photon (ChEBI)
    "g":   (WD.Q1194380, CHEBI['30212']),
    
    # Bêta Moins : Émission Bêta (WD) -> Électron (ChEBI)
    "B-":  (WD.Q306786, CHEBI['10545']),
    
    # Bêta Plus : Émission Positron (WD) -> Positron (ChEBI)
    "B+":  (WD.Q306786, CHEBI['26195']),
    
    # Conversion Interne (Electron)
    "ce":  (WD.Q877478, CHEBI['10545']),
}

# =============================================================================
# 2. SIMULATION DU FICHIER EXISTANT (Le travail du collègue)
# =============================================================================
# Dans un cas réel, remplacez cette partie par : g.parse("NUCLIDES.TTL", format="turtle")

with open("NUCLIDES.ttl", "r", encoding="utf-8") as fichier:
    existing_ttl = fichier.read()

# Initialisation du Graphe
g = Graph()
g.parse(data=existing_ttl, format="turtle")

# Liaison des préfixes pour un fichier de sortie propre
g.bind("nucl", NUCL)
g.bind("dbo", DBO)
g.bind("sio", SIO)
g.bind("chebi", CHEBI)
g.bind("wd", WD)

# =============================================================================
# 3. MOTEUR D'EXTRACTION (Scraping LARA)
# =============================================================================

def fetch_lara_data(isotope_name):
    """Télécharge et parse les données brutes du LNHB."""
    url = f"http://www.lnhb.fr/nuclides/{isotope_name}.lara.txt"
    try:
        print(f" -> Téléchargement : {url}")
        resp = requests.get(url, timeout=10)
        
        if resp.status_code == 404:
            print("    [!] Erreur 404 : Isotope inconnu chez LNHB.")
            return None
        
        # Gestion encodage (LNHB est parfois en ISO-8859-1)
        resp.encoding = resp.apparent_encoding
        content = resp.text
        
        data = {"meta": {}, "emissions": []}
        lines = content.strip().split('\n')
        is_table = False
        
        for line in lines:
            line = line.strip()
            # Détection entêtes et séparateurs
            if not line or line.startswith(("-", "=")): continue
            if "Energy (keV)" in line: is_table = True; continue
            
            parts = line.split(';')
            
            if not is_table:
                # Parsing Métadonnées (Z, T1/2...)
                if len(parts) >= 2:
                    data["meta"][parts[0].strip()] = parts[1].strip()
            else:
                # Parsing Tableau Émissions
                if len(parts) >= 5:
                    try:
                        # Nettoyage des nombres (remplacer virgule par point, etc.)
                        intensity_str = parts[2].strip().replace(',', '.')
                        energy_str = parts[0].strip().replace(',', '.')
                        
                        if not intensity_str or not energy_str: continue
                        
                        intensity = float(intensity_str)
                        
                        # FILTRE : On ignore les raies < 1% pour ne pas saturer l'ontologie
                        if intensity >= 1.0:
                            data["emissions"].append({
                                "energy": float(energy_str),
                                "intensity": intensity,
                                "type": parts[4].strip()
                            })
                    except ValueError:
                        continue 
        return data

    except Exception as e:
        print(f"    [!] Erreur technique : {e}")
        return None

# =============================================================================
# 4. MOTEUR SÉMANTIQUE (Enrichissement RDF)
# =============================================================================

def get_semantic_definition(lara_type):
    """Traduit le code texte LARA en concept RDF (URI)."""
    t = lara_type.strip()
    
    # 1. Cas simples (Table de hashage)
    if t in LARA_MAPPING:
        return LARA_MAPPING[t]
    
    # 2. Cas complexes (Rayons X avec couches K, L...)
    if t.startswith("X"):
        particle = CHEBI['30212'] # C'est un Photon
        if "K" in t:
            return (WD.Q1936356, particle) # Couche K (Wikidata)
        elif "L" in t:
            return (WD.Q14594255, particle) # Couche L
        else:
            return (WD.Q185329, particle) # Rayon X générique
            
    return (None, None)

def enrich_isotope(isotope_name):
    # 1. Récupération
    data = fetch_lara_data(isotope_name)
    if not data: return

    # 2. Identification du Sujet (URI existante du collègue)
    # LNHB utilise "Co-60", le collègue aussi. Parfait.
    subject_uri = NUCL[isotope_name]
    
    # 3. Ajout des Propriétés Globales (DBpedia)
    meta = data["meta"]
    
    # Demi-vie (Convertie en float, unité implicite secondes selon standard SI)
    if "Half-life (s)" in meta:
        try:
            val_str = meta["Half-life (s)"].split()[0] # Retire les incertitudes/commentaires
            val = float(val_str)
            g.add((subject_uri, DBO.halfLife, Literal(val, datatype=XSD.double)))
        except: pass
        
    # Numéro Atomique
    if "Z" in meta:
        g.add((subject_uri, DBO.atomicNumber, Literal(int(meta["Z"]), datatype=XSD.integer)))

    # 4. Ajout des Émissions (Structure SIO + Standards)
    count_emissions = 0
    for em in data["emissions"]:
        # Création d'un nœud anonyme pour l'événement d'émission
        emission_node = BNode()
        
        # Le nucléide "a pour résultat" cette émission (SIO)
        g.add((subject_uri, SIO.hasOutput, emission_node))
        
        # Données quantitatives (DBpedia pour les propriétés "plates")
        g.add((emission_node, DBO.energy, Literal(em["energy"], datatype=XSD.double)))
        g.add((emission_node, DBO.percentage, Literal(em["intensity"], datatype=XSD.double)))
        
        # Typage Sémantique (Le Mapping Intelligent)
        process_uri, particle_uri = get_semantic_definition(em["type"])
        
        if process_uri:
            # "Ceci est une désintégration Alpha/Gamma..."
            g.add((emission_node, RDF.type, process_uri))
        else:
            # Fallback si type inconnu
            g.add((emission_node, RDFS.label, Literal(f"Emission type {em['type']}")))
            
        if particle_uri:
            # "Cela produit un électron/photon..."
            g.add((emission_node, SIO.hasProduct, particle_uri))
            
        count_emissions += 1
        
    print(f"    -> Enrichi avec {count_emissions} émissions majeures (>1%).")

# =============================================================================
# 5. EXÉCUTION
# =============================================================================

# Liste des isotopes à traiter (Doivent correspondre aux noms LARA)
target_list = [
    "Ac-225", "Ac-228", "Ag-109m", "Ag-110", "Ag-110m", "Ag-111", "Al-26", "Am-241", "Am-243", "Ar-37", "Ar-41",
    "As-76", "Au-195", "Au-198", "Au-199", "Ba-133", "Ba-137m", "Ba-140", "Be-7", "Bi-207", "Br-82", "C-11", "C-14",
    "Ca-41", "Ca-45", "Ca-47", "Cd-109", "Ce-139", "Ce-141", "Ce-144", "Cl-36", "Cm-242", "Cm-243", "Cm-244", "Co-56",
    "Co-57", "Co-58", "Co-60", "Cr-51", "Cs-131", "Cs-134", "Cs-137", "Cu-64", "Er-169", "Eu-152", "Eu-154", "Eu-155",
    "F-18", "Fe-55", "Fe-59", "Ga-67", "Ga-68", "Gd-148", "Gd-153", "Ge-68", "H-3", "Hg-197", "Hg-203", "Ho-166",
    "Ho-166m", "I-123", "I-124", "I-125", "I-129", "I-131", "In-111", "In-113m", "Ir-192", "K-40", "K-42", "Kr-85",
    "La-140", "Lu-177", "Mn-52", "Mn-54", "Mn-56", "Mo-99", "Na-22", "Na-24", "Nb-93m", "Nb-94", "Nb-95", "Ni-63",
    "Np-237", "P-32", "P-33", "Pa-231", "Pa-233", "Pb-203", "Pb-210", "Pm-147", "Po-208", "Po-209", "Po-210", "Pr-144",
    "Pu-238", "Pu-239", "Pu-240", "Pu-241", "Pu-242", "Ra-223", "Ra-226", "Ra-228", "Rb-86", "Re-186", "Re-188",
    "Rh-103m", "Rh-106", "Rn-222", "Ru-103", "Ru-106", "S-35", "Sb-124", "Sb-125", "Sc-46", "Sc-47", "Se-75", "Sm-151",
    "Sm-153", "Sn-113", "Sr-85", "Sr-87m", "Sr-89", "Sr-90", "Ta-182", "Tb-160", "Tb-161", "Tc-95", "Tc-95m", "Tc-99",
    "Tc-99m", "Te-123m", "Te-132", "Th-228", "Th-229", "Th-230", "Th-232", "Tl-201", "Tl-202", "Tl-204", "Tm-170",
    "U-232", "U-233", "U-234", "U-235", "U-236", "U-238", "W-185", "Xe-127", "Xe-131m", "Xe-133", "Y-88", "Y-90",
    "Yb-169", "Zn-65", "Zr-95"
]

print("--- Démarrage de l'enrichissement sémantique ---")

for iso in target_list:
    enrich_isotope(iso)

# Sauvegarde
output_file = "NUCLIDES_FINAL.ttl"
g.serialize(destination=output_file, format="turtle")

print("-" * 40)
print(f"Succès ! Fichier généré : {output_file}")
print("Vous pouvez maintenant ouvrir ce fichier dans Protégé ou Fuseki.")

# Aperçu pour l'utilisateur
print("\n--- Aperçu des dernières lignes (Turtle) ---")
print(g.serialize(format="turtle")[-600:])