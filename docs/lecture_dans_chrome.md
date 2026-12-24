# Sites à lire dans Chrome

Le robot tourne sur les serveurs de GitHub. Certains sites les refusent : Workday répond « trop de requêtes » (429) dès la
première demande depuis le 06/12/2026, JobTeaser et quelques sites carrières ne répondent pas aux robots. Ces sites se
lisent à la main dans Chrome, une page à la fois, comme le ferait une personne.

Règles : aucun captcha ni blocage contourné ; un site qui refuse est laissé tranquille et noté ; cookies non essentiels
refusés ; rien n'est envoyé, aucun formulaire rempli.

## Workday

Pour chaque site : ouvrir `https://<hôte>/fr-FR/<site>?q=stage%20strat%C3%A9gie`, attendre 6 s, puis lire les intitulés :

```js
const L=[...document.querySelectorAll('[data-automation-id=jobTitle]')].map(a=>a.innerText.slice(0,90)+' ~ '+((a.closest('li')||a).innerText||'').replace(/\s+/g,' ').replace(a.innerText,'').slice(0,60));
L.length+' # '+L.join(' || ').slice(0,970)
```

Refaire avec `q=stage%20conseil`, `q=intern%20strategy` et `q=business%20analyst` sur les sites qui ont beaucoup d'offres.
Autre voie, à essayer : chaque robots.txt Workday annonce un plan du site (`https://<hôte>/<site>/siteMap.xml`) qui donne
toutes les offres en une seule page.

| Entreprise | Hôte et site |
|---|---|
| Air Liquide | airliquidehr.wd3.myworkdayjobs.com/AirLiquideExternalCareer |
| Airbus | ag.wd3.myworkdayjobs.com/Airbus |
| Accenture | accenture.wd103.myworkdayjobs.com/AccentureCareers |
| AG2R La Mondiale | ag2rlamondiale.wd3.myworkdayjobs.com/Candidats |
| Ardian | ardian.wd103.myworkdayjobs.com/ArdianCareers |
| AstraZeneca | astrazeneca.wd3.myworkdayjobs.com/Careers |
| Banque de France | bdf.wd103.myworkdayjobs.com/recrutement-banque-de-France |
| Bristol Myers Squibb | bristolmyerssquibb.wd5.myworkdayjobs.com/BMS |
| Chanel | cc.wd3.myworkdayjobs.com/ChanelCareers |
| Eiffage | eiffage.wd3.myworkdayjobs.com/eiffage_careers |
| FTI Consulting | fticonsulting.wd108.myworkdayjobs.com/FTIConsultingCareers |
| Kering | kering.wd3.myworkdayjobs.com/Kering |
| LFB | lfb.wd3.myworkdayjobs.com/lfb_external_careers |
| Longchamp | longchamp.wd116.myworkdayjobs.com/Longchamp_Careers |
| Michelin | michelinhr.wd3.myworkdayjobs.com/Michelin |
| Murex | murex.wd3.myworkdayjobs.com/MurexCareerPage1 |
| Novartis | novartis.wd3.myworkdayjobs.com/Novartis_Careers |
| Onepoint | onepoint.wd3.myworkdayjobs.com/OnepointFR |
| Paris Saint-Germain | parissaintgermain.wd3.myworkdayjobs.com/rejoigneznous |
| Pernod Ricard | pernodricard.wd3.myworkdayjobs.com/pernod-ricard |
| Pfizer | pfizer.wd1.myworkdayjobs.com/PfizerCareers |
| Pierre Fabre | pierrefabre.wd3.myworkdayjobs.com/External_Career_Site |
| Pluxee | pluxee.wd3.myworkdayjobs.com/Pluxee_Career_Site |
| Richemont | richemont.wd3.myworkdayjobs.com/richemont |
| Saur | saur.wd103.myworkdayjobs.com/SAUR-Career |
| Stellantis | stellantis.wd3.myworkdayjobs.com/External_Career_Site_ID01 |
| Swiss Life AM | swisslife.wd3.myworkdayjobs.com/swiss_life_asset_managers_career_site |
| Unibail-Rodamco-Westfield | urw.wd3.myworkdayjobs.com/urw_career_site |
| Valeo | valeo.wd3.myworkdayjobs.com/valeo_jobs |

## Welcome to the Jungle

Le robot lit le plan du site (toutes les offres, avec titre, ville et date), mais le site lui refuse les fiches (403). Les
offres arrivent donc sans texte ni date de début : la fiche se lit dans un navigateur ou avec un outil de lecture de page.

## Autres sites

- JobTeaser, du plus récent au plus ancien : `https://www.jobteaser.com/fr/job-offers?contract=internship&q=<mots>&sort=recency`
- Indeed, 3 derniers jours : `https://fr.indeed.com/jobs?q=<mots>&l=Paris+(75)&fromage=3&sort=date&radius=25`
- SUEZ : `https://hris-suez.csod.com/ux/ats/careersite/10/home?c=hris-suez&sq=stage`
- Saint-Gobain : `https://joinus.saint-gobain.com/fr`, filtre « Stage », puis « Direction Générale »
- Bouygues, Colas, Equans : `https://joining.bouygues.com/global/fr/search-results?keywords=stage%20strat%C3%A9gie`
- Safran : `https://www.safran-group.com/fr/offres?search=strat%C3%A9gie&contracts%5B%5D=Stage`
- Air France : `https://recrutement.airfrance.com/offre-de-emploi/liste-offres.aspx`

Mots à chercher : stratégie, strategy, consultant, consulting, conseil, business analyst, transformation, chief of staff,
plan stratégique, chargé de mission, market intelligence.
