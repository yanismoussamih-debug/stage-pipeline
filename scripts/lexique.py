"""Reconnaissance des offres : toutes les façons d'écrire un stage et un rôle du périmètre (stratégie, M&A, deals,
investissement, bureau de la direction, conseil), en français et en anglais, avec abréviations, écriture inclusive et
fautes de frappe fréquentes.

Tout est comparé sur un texte normalisé (minuscules, sans accents, « consultant·e » -> « consultant », ponctuation ->
espace, « & » gardé) : « Stratégie », « STRATEGIE », « Stratgie » (accent perdu), « Startegy » tombent dans la même case.

Décision sur l'intitulé (entreprises hors cabinets) :
  EXCLU    métier hors cible net (juriste, ingénieur, comptable, recruteur, vendeur…) : écarté, même avec « M&A »
  CŒUR     rôle du périmètre écrit dans l'intitulé : retenu, même si un métier « mou » est cité (« Stratégie Marketing »)
  ADJACENT rôle voisin (transformation, business development, chargé de mission…) sans métier mou
  VAGUE    intitulé sans rôle (« Intern – Paris », « Analyste », « Visiting Associate ») : la page est ouverte et le
           rôle est lu dans le texte de l'offre
Les règles sont vérifiées sur les intitulés de l'onglet « Offres à viser » (scripts/test_lexique.py).
"""

from __future__ import annotations

import re
import unicodedata

INCLUSIVE = re.compile(r"(?<=[a-z])(?:[.\-·•]e|\(e\)|\(ne\)|\.ne)(?=s?\b)")


def norm(text: str | None) -> str:
    t = (text or "").replace("·", ".").replace("•", ".")
    # apostrophes et tirets typographiques (’ – —) -> espace, sinon « d’innovation » devient « dinnovation »
    t = "".join(ch if ch.isalnum() or ch.isspace() or ord(ch) < 128 else " " for ch in t)
    t = unicodedata.normalize("NFKD", t).encode("ascii", "ignore").decode("ascii").lower()
    t = INCLUSIVE.sub("", t)
    t = re.sub(r"\s*&\s*", " & ", t)
    t = re.sub(r"[^a-z0-9&]+", " ", t).strip()
    # adresses Welcome to the Jungle : « chargé·e de mission » -> « charge e de mission », « chef·fe » -> « chef fe »
    t = INCLUSIVE_SLUG.sub(r"\1", t)
    return t.replace("strategic student program", "").strip()  # programme de stages techniques de Siemens


INCLUSIVE_SLUG = re.compile(r"\b(charge|chef|consultant|assistant|analyste|associe|adjoint|attache|delegue|etudiant|coordinateur"
                            r"|coordonnateur|directeur|responsable|stagiaire|ingenieur|developpeur) (?:e s|es|e|fe|ne|rice|trice|euse)\b")


def _rx(*parts: str) -> re.Pattern:
    return re.compile("|".join(f"(?:{p})" for p in parts))


# --- stage : mots, abréviations, fautes ---------------------------------------------------------------------------
STAGE = _rx(
    r"\bstages?\b", r"\bstagiaires?\b", r"\binterns?\b", r"\binternships?\b", r"\binter?n?ship\w*\b", r"\binterniship\b",
    r"\binternhip\b", r"\btrainee\w*\b", r"\b[pst]fe\b", r"\bprojet de fin d etudes?\b", r"\bfin d etudes?\b",
    r"\bend of stud\w*\b", r"\bcesure\b", r"\bgap year\b", r"\boff cycle\b", r"\blong term internship\b",
    r"\bvisiting (?:associate|consultant|analyst)\b", r"\bworking student\b", r"\bwerkstudent\w*\b", r"\bpraktik\w*\b",
    r"\bpracticum\b",
    # ajoutés le 25/12/2026 (Yanis : « plein d'autres mots »), y compris Benelux, Suisse, Golfe et Maroc
    r"\bstagiair\w*\b", r"\bpfa\b", r"\bindustrial placement\b", r"\b(?:6|six) months? placement\b",
    r"\bplacement (?:year|student)\b", r"\bco ?op (?:program\w*|student|trainee|intern)\b",
    r"\bseasonal (?:analyst|associate)\b", r"\bstage de cesure\b", r"\bannee de cesure\b")

# --- rôles du périmètre ----------------------------------------------------------------------------------------------
STRAT = _rx(r"\bstrat\w*", r"\bstarteg\w*", r"\bstratergy\b", r"\bstategy\b", r"\bstrategist\w*",
            r"\bprojets? strat\w*", r"\bplan(?:ification)? strat\w*", r"\bplan (?:a )?(?:moyen|long) terme\b",
            r"\blong term plan\w*", r"\bveille strat\w*", r"\bintelligence economique\b", r"\bcompetitive intelligence\b",
            r"\btransformation office\b", r"\bvalue creation\b", r"\bcreation de valeur\b",
            # plan, planification, feuille de route (25/12/2026)
            r"\bplans? (?:de transformation|de performance|de developpement|d entreprise|d affaires|directeurs?)\b",
            r"\bplans? (?:a )?\d+ ans\b", r"\bschemas? directeurs?\b", r"\bfeuilles? de route\b", r"\broad ?maps?\b",
            r"\b(?:corporate|business|enterprise|integrated|long range|mid term) plan(?:s|ning)?\b",
            r"\bplanification (?:d entreprise|et performance|et pilotage)\b", r"\bdirection du plan\b",
            r"\bprospectives?\b", r"\bforesight\b", r"\bgo to market\b", r"\bgtm\b", r"\bbusiness (?:models?|cases?)\b",
            r"\bmodeles? (?:economiques?|d affaires)\b", r"\bintelligence (?:marches?|de marche|concurrentielle)\b",
            r"\bmarket (?:entry|intelligence|insights?)\b", r"\bbenchmark\w*", r"\bbusiness transformation\b",
            r"\bcorporate transformation\b", r"\btransformation (?:groupe|d entreprise|des organisations)\b")
MA = _rx(r"\bm ?& ?a\b", r"\bm and a\b", r"\bm et a\b", r"\bmna\b", r"\bfusions?\b", r"\bmergers?\b",
         r"\bacquisitions?\b", r"\bcorp(?:orate)? ?dev\w*", r"\bdeveloppement (?:corporate|externe)\b",
         r"\bcroissance externe\b", r"\bexternal growth\b", r"\bbuild ups?\b", r"\bpost merger\b", r"\bpmi\b",
         r"\bcarve outs?\b", r"\btransactions?\b")
DEALS = _rx(r"\bdeals?\b", r"\bdeal ?flow\b", r"\blev ?fin\b", r"\bbanque d investissement\b", r"\bdue diligences?\b", r"\bvaluations?\b", r"\bevaluation (?:financiere|d entreprises?)\b",
            r"\bmodelisation financiere\b", r"\bfinancial model\w*", r"\brestructur\w*", r"\bturnaround\b",
            r"\bdebt advisory\b", r"\bfinancial advisory\b", r"\bcorporate finance\b", r"\bfinance d entreprise\b",
            r"\b[ed]cm\b", r"\bcapital markets\b", r"\bmarches de capitaux\b", r"\bleveraged\b", r"\blbo\b",
            r"\bacquisition finance\b", r"\bfinancements? (?:structures?|d acquisition)\b", r"\bstructured finance\b",
            r"\bcoverage\b", r"\borigination\b", r"\binvestment banking\b", r"\bbanque d affaires\b",
            r"\bconseil financier\b", r"\bcorporate banking\b")
INVEST = _rx(r"\bprivate equity\b", r"\bcapital (?:investissement|developpement|risque|transmission)\b",
             r"\bventure\w*", r"\bvc\b", r"\bgrowth equity\b", r"\binvestment\w*", r"\binvestissements?\b",
             r"\binvestor relations\b", r"\brelations? investisseurs?\b", r"\bparticipations\b",
             r"\bprivate (?:markets?|capital|credit|debt)\b", r"\bfamily office\b", r"\bgestion de participations\b")
DG = _rx(r"\bchief of staff\b", r"\bcos\b", r"\bbras droits?\b", r"\bright hand\b", r"\bceo\b", r"\bpdg\b",
         r"\bfounders? associate\b", r"\bfounder s associate\b", r"\bfounding associate\b",
         r"\boffice of the (?:ceo|chairman|president|cfo|coo|group)\b", r"\b(?:ceo|cfo|coo|president|chairman) office\b",
         r"\bcabinet du (?:president|pdg|directeur general|dg)\b", r"\bdirection generale\b", r"\bpresidence\b",
         r"\bsecretari\w* general\w*", r"\bsecretaire general\w*", r"\bgeneral secretar\w*",
         r"\baupres (?:de la |du |de l |des )?(?:direction|president|pdg|dg|ceo|secretaire|directeur|directrice|dga|comex)",
         r"\bcomex\b", r"\bexecutive committee\b", r"\bbusiness manager\b", r"\bchef de cabinet\b",
         r"\bstrategy office\b", r"\bexecutive office\b", r"\bconseill\w* (?:du|de la) (?:president|presidente|direction)\b")
CONSEIL_FORT = _rx(r"\bconseil interne\b", r"\bconsultants? internes?\b", r"\binternal consult\w*",
                   r"\bin house consult\w*", r"\bstrategy consult\w*", r"\bmanagement consult\w*",
                   r"\bvisiting (?:associate|consultant|analyst)\b", r"\bassociate consultant\b", r"\bbusiness anal[iy]st\w*",
                   r"\banalystes? (?:business|d affaires|metiers?|de gestion strategique)\b", r"\bbusiness (?:scientist|translator)\b",
                   r"\bconseil en (?:management|organisation|transformation|innovation|operations?|performance)\b",
                   r"\b(?:conseil|consult\w*) (?:en |in )?(?:strateg\w*|management)\b",
                   r"\bconsulting (?:analyst|associate)\b", r"\bjunior consultant\b",
                   r"\bgap year program\w*", r"\bbusiness analy(?:st|sis)\w*", r"\beconomist\w*", r"\beconomiste\b", r"\beconomic (?:analyst|consult\w*)",
                   r"\bcompetition (?:practice|economics)\b", r"\betudes economiques\b")
CORE = [("stratégie", STRAT), ("M&A", MA), ("deals / financement", DEALS), ("investissement", INVEST),
        ("direction générale", DG), ("conseil", CONSEIL_FORT)]

ADJ = _rx(r"\btransformation\w*", r"\bperformance\w*", r"\bpilotage\b", r"\bpmo\b", r"\bprogram(?:me)?s?\b",
          r"\bproject (?:manager|officer|lead)\b", r"\bchef(?:fe)? de projets?\b",
          r"\bcharges? (?:de|d) (?:missions?|projets?|etudes?|affaires)\b", r"\bmarket (?:analyst|analysis|intelligence|research)\b",
          r"\betudes? de marches?\b", r"\bbusiness (?:insights?|intelligence|development|developer|design|performance)\b",
          r"\bdeveloppement (?:commercial|international|des affaires|business)\b", r"\bpartenariats?\b",
          r"\bpartnerships?\b", r"\bpricing\b", r"\brevenue manag\w*", r"\bpolitique (?:de )?prix\b",
          r"\bprix (?:produits?|de vente)\b", r"\bstart ?ups?\b", r"\basset manag\w*", r"\bcapital management\b",
          r"\bbusiness develop\w*", r"\bbusiness analytics\b", r"\bbusiness associate\b", r"\bexpansion\b",
          r"\bmarket entry\b", r"\bnew markets?\b", r"\bdeveloppement (?:retail|immobilier|reseau|du reseau|de reseau)\b",
          r"\banalyste developpement\b", r"\bproject (?:coordinat\w*|management)\b", r"\bcoordinat\w* de projets?\b",
          r"\bamelioration continue\b", r"\bcontinuous improvement\b", r"\boperational excellence\b",
          r"\bexcellence operationnelle\b", r"\blean\b", r"\bgouvernance d entreprises?\b", r"\bcorporate governance\b",
          r"\brevenue growth\b", r"\brgm\b", r"\bincubat\w*", r"\baccelerat\w*", r"\borgani[sz]ation\b",
          r"\bchange management\b", r"\bconduite du changement\b", r"\bbusiness process\w*",
          r"\bveille (?:concurrentielle|marche|marches)\b", r"\bcorporate affairs\b", r"\bbizops\b", r"\boperations?\b",
          r"\binnovation\b", r"\bnew business\b", r"\bfinanc\w*", r"\bconsult\w*", r"\bconseil\b", r"\badvisory\b",
          r"\bfonds?\b", r"\bfunds?\b", r"\bportfolio\b", r"\bprojets?\b", r"\bpilot\w*", r"\bpractice\b",
          # ajoutés le 25/12/2026
          r"\bprogram(?:me)? manag\w*", r"\bproject office\b", r"\bprojects?\b", r"\bcadrage\b", r"\bplan d actions?\b",
          r"\b(?:executive|general) management\b", r"\bmanagement intern\b",
          r"\bcharges? (?:de|d) (?:developpement|coordination|analyses?|pilotage|veille|innovation|performance|organisation"
          r"|planification|conseil|transformation)\b",
          r"\banalystes? (?:marches?|performance|etudes?|projets?|organisation|concurrence|operations?|process\w*)\b",
          r"\b(?:operations?|performance|process|project|research|insights?|policy|market|commercial excellence) analysts?\b",
          r"\b(?:business|consumer|customer|strategic) insights?\b", r"\bprocess (?:improvement|excellence|optimi\w*)\b",
          r"\boptimisation (?:des process\w*|de la performance|des couts|des organisations|operationnelle)\b",
          r"\bcost (?:optimi\w*|excellence|transformation)\b", r"\bbusiness excellence\b", r"\bcommercial excellence\b",
          r"\bspecial projects?\b", r"\bentrepreneur in residence\b", r"\bgrowth (?:analyst|associate|operations|initiatives)\b",
          r"\betudes? (?:sectorielles?|et prospective|et strategie|economiques?)\b", r"\bpolitiques publiques\b",
          r"\bpublic sector\b", r"\bsecteur public\b", r"\bdeveloppement (?:strategique|de l activite|d activites?)\b",
          r"\bmissions? transvers\w*", r"\btransvers\w*", r"\bnew ventures?\b", r"\bventure building\b",
          r"\bresponsables? developpement\b")

# --- métiers hors cible ----------------------------------------------------------------------------------------------
HARD_OFF = _rx(
    r"\bjuristes?\b", r"\bavocats?\b", r"\blegal\b", r"\bparalegal\b", r"\blawyer\b",
    r"(?<!bras )\bdroit (?:des|du|de la|de l|social|fiscal|public|prive|bancaire|immobilier|penal|boursier|financier)\b",
    r"\bingenieurs?\b", r"(?<!value )\bengineer\w*", r"(?<!business )\bdevelopp?eu\w*", r"(?<!business )\bdeveloper\w*", r"\bdevops\b", r"\bsoftware\b",
    r"\bfull ?stack\b", r"\bfront ?end\b", r"\bback ?end\b", r"\bdata scien\w*", r"\bdata engineer\w*",
    r"\bmachine learning\b", r"\bcyber\w*", r"\bsoc\b", r"\bpentest\w*", r"\bcomptab\w*", r"\baccount(?:ing|ant)\b",
    r"\bauditeur\w*", r"\baudit (?:interne|externe|financier|des systemes|it)\b", r"\bexpert comptable\b",
    r"\bpaie\b", r"\bpayroll\b", r"\brecrut\w*", r"\brecruit\w*", r"\btalent acquisition\b", r"\bvendeu\w*",
    r"\bsales associate\b", r"\bconseill\w* de vente\b", r"\bservice clients?\b", r"\bcustomer (?:service|care|support)\b",
    r"\bhse\b", r"\bqualite\b", r"\bquality\b", r"\blogisti\w*", r"\bentrepot\b", r"\bfiscal\w*", r"\btax\b",
    r"\btva\b", r"\bdouanes?\b", r"\bprix de transfert\b", r"\btransfer pricing\b",
    r"\bassistant\w* (?:de direction|administrati\w*|commercia\w*|rh)\b", r"\badministrati\w*",
    r"\boffice manager\b", r"\bevenementiel\w*", r"\bevents?\b", r"\bcommunity manager\b", r"\bcontent creator\b",
    r"\binfluence\w*", r"\bsocial media\b", r"\breseaux sociaux\b", r"\bgraphi\w*", r"\bux\b", r"\bui\b",
    r"\bclinical\b", r"\bclinique\b", r"\bpharmacovigilance\b", r"\bregulatory\b", r"\breglementaire\b",
    r"\bmedical\b", r"\br ?& ?d\b", r"\brelations? presse\b", r"\bpress\b", r"\bsponsoring\b", r"\bqvct\b",
    r"\bsante au travail\b", r"\bdoctrine\b", r"\bequity research\b", r"\banalyste actions\b", r"\btrading\b",
    r"\btrader\b", r"\bsales trading\b", r"\bstructuration\b", r"\bquant\w*",
    # bruit vu au premier passage élargi (25/12/2026)
    r"\btesteu\w*", r"\btests? (?:fonctionnels|de systemes|automatis\w*)\b", r"\bautomatisation de tests\b", r"\bsplunk\b",
    r"\bgitlab\b", r"\btoxicolog\w*", r"\bqh?se\b", r"\bfood (?:and|&) beverage\b", r"\binternal audit\b")
SOFT_OFF = _rx(
    r"\bmarketing\b", r"\bmerchandis\w*", r"\bcommunication\w*", r"\bbrand\w*", r"\bmarques?\b", r"\bcrm\b",
    r"\be ?commerce\b", r"\btrade\b", r"\bcategory manag\w*", r"\bdata\b", r"\bit\b", r"\bsi\b", r"\binformatique\b",
    r"\bsupply chain\b", r"\bachats?\b", r"\bprocurement\b", r"\bpurchasing\b", r"\bsourcing\b",
    r"\bcontrole de gestion\b", r"\bcontroleu\w* de gestion\b", r"\bfp ?& ?a\b", r"\bcontroller\b", r"\btresorerie\b",
    r"\btreasury\b", r"\bactuari\w*", r"\bsupport\b", r"\bdeploiement\b", r"\bdeployment\b", r"\bimplementation\b",
    r"\bonboarding\b", r"\bproduct (?:owner|manager)\b", r"\brh\b", r"\bressources humaines\b", r"\bhuman resources\b",
    r"\bhr\b", r"\btalents?\b", r"\bdesign\w*", r"\bactivation\b", r"\bmedias?\b", r"\bplurimedia\b", r"\bplanneur\b",
    r"\bplanning\b", r"\bsales\b", r"\bventes?\b", r"\bbdr\b", r"\bsdr\b", r"\bcustomer success\b",
    r"\baccount manag\w*", r"\bkey account\b")
# thèmes : écartés seuls, gardés quand l'intitulé dit aussi conseil / transformation / projet / pilotage
# (« Consultant Transformation Digitale », « Chargé de projets RSE », « Data & Pilotage » : stratégie appliquée)
THEME = _rx(r"\bdata\b", r"\bit\b", r"\bsi\b", r"\binformatique\b", r"\bsecurite\b", r"\bsecurity\b",
            r"\bconformite\b", r"\bcompliance\b", r"\brisques?\b", r"\brisk\b", r"\bsap\b", r"\berp\b",
            r"\bcloud\b", r"\bai\b", r"\bia\b", r"\bdigital\w*", r"\bnumerique\b", r"\brse\b", r"\besg\b",
            r"\bsustainab\w*", r"\bdurab\w*", r"\bextra financier\w*", r"\btech\w*")
# du conseil, même quand l'intitulé cite une fonction (« Consultant Supply Chain & Operations », « Consultant
# administration publique », « Consultant qualité et performance opérationnelle ») : ajouté le 25/12/2026
CONSULTANT = _rx(r"\bconsultants?\b", r"\bconsulting\b", r"\bcabinet de conseil\b", r"\bconseil en\b", r"\badvisory\b")
FONCTION_OK = ("supply chain", "achat", "achats", "procurement", "sourcing", "deploiement", "deployment", "implementation",
               "organisation", "administratif", "administration", "administrations", "administrative", "logistique",
               "logistics", "qualite", "quality")
RH_OK = _rx(r"\btransformation\b", r"\borgani[sz]ation\b", r"\bstrat\w*", r"\bchange\w*", r"\bchangement\b")
RH_MOTS = ("rh", "ressources humaines", "human resources", "hr", "talent", "talents")
# finance : gardée en Île-de-France, écartée dans les autres zones (Yanis, 25/12/2026 : conseil et stratégie, pas la finance)
FIN_SEULE = _rx(r"\bfinanc\w*", r"\bfonds?\b", r"\bfunds?\b", r"\basset manag\w*", r"\bcapital management\b",
                r"\bportfolio\b", r"\bbank\w*", r"\bcredit\b", r"\bequity\b", r"\bwealth\b", r"\bmarkets? analyst\b",
                r"\bmarches financiers\b", r"\binvestment\w*", r"\bcontrol\w*", r"\btransactions?\b", r"\bfp ?& ?a\b",
                r"\bir\b", r"\bprivate (?:debt|markets?)\b", r"\bcharges? d affaires (?:entreprises?|professionnels|entrepreneurs|pme)\b",
                r"\bmarche des (?:particuliers|professionnels|entreprises)\b")
SENIOR = _rx(r"\bmanagers?\b", r"\bsenior\b", r"\bdirect(?:eur|rice|or)\b", r"\bprincipal\b", r"\bpartner\b",
             r"\bexperience\w*\b", r"\bexperimente\w*\b", r"\bconfirme\w*\b", r"\blead\b", r"\bhead of\b", r"\bvp\b")
GENERIC = _rx(r"\banalyst\w*", r"\banalyste\w*", r"\bassociates?\b", r"\bassistant\w*", r"\bjunior\b",
              r"\bcharge\w* de missions?\b", r"\bgraduate\w*", r"\bprogram(?:me)?\b", r"\bentry level\b",
              r"\byoung professional\w*", r"\bjunior\b")
FUND_CATS = ("Fonds d'investissement", "Banque d'affaires")
FILLER = set("""stage stages stagiaire stagiaires intern interns internship internships intership trainee traineeship pfe sfe
fin d etudes etude end of studies study cesure gap year off cycle long term working student visiting h f x m d w nb e
mois month months semaine semaines weeks paris france ile idf la defense le les des du de l en et a au aux pour sur with
in for the an of and & to at on offre offer janvier fevrier mars avril mai juin juillet aout septembre octobre novembre
decembre january february march april may june july august september october november december semestre semester er
1er 2nd asap starting start debut immediat programme program junior assistant assistante analyst analyste analysts
analystes associate associates charge chargee mission missions graduate graduates entry level young professional
professionals europe emea team equipe middle east gcc benelux belgium belgique suisse switzerland maroc morocco uae ksa saudi
arabia luxembourg brussels bruxelles geneve geneva dubai riyadh riyad casablanca lyon lille marseille bordeaux toulouse
nantes office genders all""".split())


def core_hits(text: str) -> list[str]:
    t = norm(text)
    return [name for name, rx in CORE if rx.search(t)]


def finance_seule(title: str) -> bool:
    """L'intitulé ne parle que de finance (M&A, deals, investissement, fonds, crédit…), sans stratégie ni conseil."""
    t = norm(title)
    # « IR Advisory », « Debt Advisory » : de la finance ; « Consulting – Financial Services » : du conseil
    if re.search(r"\bconseil marche des (?:particuliers|professionnels|entreprises)\b", t):  # guichet de banque
        return True
    if (STRAT.search(t) or CONSEIL_FORT.search(t) or DG.search(t)
            or re.search(r"\bconsult\w*|\bconseil\b(?! financier)", t)):
        return False
    return bool(MA.search(t) or DEALS.search(t) or INVEST.search(t) or FIN_SEULE.search(t))


def is_stage(text: str) -> bool:
    t = norm(text)
    return bool(STAGE.search(t)) or any(w in t.replace(" ", "") for w in ("internship", "stagiaire"))


def role(title: str, categorie: str = "", names: list[str] | tuple = ()) -> tuple[str | None, str]:
    """(« Cœur » / « Adjacent » / « Vague » / None, motif). « Vague » : à décider sur le texte de l'offre.
    `names` : noms de l'employeur, ignorés pour juger si l'intitulé est vague (« Oliver Wyman - Intern - Paris »)."""
    t = norm(title)
    conseil = bool(CONSULTANT.search(t))
    hard = next((m for m in HARD_OFF.finditer(t) if not (conseil and m.group(0) in FONCTION_OK)), None)
    if hard:
        return None, f"hors cible ({hard.group(0)})"
    core = [name for name, rx in CORE if rx.search(t)]
    if core:
        return "Cœur", ""
    if categorie in FUND_CATS and re.search(r"\b(?:infrastructure|real estate|immobilier|real assets|buyout|expansion|growth"
                                            r"|co ?invest\w*|secondar\w*|private (?:credit|debt|markets)|dette privee"
                                            r"|(?:mid|large|small) ?cap|equity|fonds?|funds?|analyste?|associate"
                                            r"|long term internship|stage long)\b", t):
        return "Cœur", ""
    if categorie in FUND_CATS and re.search(r"\b(?:sustainab\w*|durab\w*|esg|impact|value creation|portfolio)\b", t):
        return "Adjacent", ""
    soft = SOFT_OFF.search(t)
    # « Consultant AI Advisory – Data & AI » : du conseil dans une équipe data, pas un poste de data analyst
    if soft and soft.group(0) in ("data", "it", "si", "informatique") and re.search(r"\b(?:advisory|consulting)\b", t):
        return "Adjacent", ""
    if soft and conseil and (soft.group(0) in FONCTION_OK or soft.group(0) in RH_MOTS and RH_OK.search(t)):
        return "Adjacent", ""
    if ADJ.search(t):
        return (None, f"hors cible ({soft.group(0)})") if soft else ("Adjacent", "")
    if soft:
        return None, f"hors cible ({soft.group(0)})"
    theme = THEME.search(t)
    if theme:
        return None, f"hors cible ({theme.group(0)})"
    # « vague » seulement si l'intitulé ne dit RIEN du métier (« Intern – Paris », « Analyst (6-month internship) ») ;
    # « Actuaire ALM – Stage », « Chef de produit – Stage » disent un métier hors périmètre : écartés
    own = {w for n in names for w in norm(n).split()}
    rest = [w for w in t.split() if w not in FILLER and w not in own and not w.isdigit()]
    if (GENERIC.search(t) or is_stage(t)) and len(rest) <= 1:
        return "Vague", "intitulé sans rôle : lu dans le texte de l'offre"
    return None, "rôle hors stratégie / M&A / investissement / conseil"


def role_from_text(text: str) -> tuple[str | None, str]:
    """Intitulé vague : le rôle se lit dans le début du texte (au moins deux familles du périmètre, ou une famille
    citée deux fois), et le texte ne décrit pas surtout un métier hors cible."""
    t = norm((text or "")[:4000])
    if not t:
        return None, "intitulé vague, texte non lu"
    fams = {name: len(rx.findall(t)) for name, rx in CORE}
    strong = {k: v for k, v in fams.items() if v}
    hard = len(HARD_OFF.findall(t))
    if (len(strong) >= 2 or max(fams.values()) >= 3) and hard < sum(strong.values()):
        return "Adjacent", "rôle lu dans le texte (" + ", ".join(strong) + ")"
    return None, "intitulé vague, texte hors périmètre"


def worth_reading(title: str, categorie: str = "", names: list[str] | tuple = ()) -> bool:
    """Entreprises : l'intitulé mérite-t-il qu'on ouvre la page ? (Cœur, Adjacent ou Vague)."""
    return role(title, categorie, names)[0] is not None


def cabinet_worth_reading(title: str) -> bool:
    """Cabinets : en plus des intitulés « stage / intern », les postes juniors sans le mot (« Strategy Analyst F/H »,
    « Analyste H/F - Offre de stage », « Founder's Associate - PFE 2027 ») ; jamais les postes seniors."""
    t = norm(title)
    if SENIOR.search(t) or HARD_OFF.search(t):
        return False
    return is_stage(t) or bool(GENERIC.search(t)) or bool(core_hits(title))
