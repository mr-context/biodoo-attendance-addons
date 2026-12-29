# Guide RH — du pointage au bulletin

Ce guide suit une semaine ordinaire d'un responsable RH. Chaque écran cité est
dans le menu **Présences**, sauf mention contraire.

## 1. Chaque matin : « À corriger »

Présences → Contrôle des pointages → **À corriger**. Y arrivent seulement les
pointages qui demandent une action :

- **sortie oubliée** (l'employé n'a pas pointé en partant). Ce n'est jamais une
  absence : il reste présent ce jour-là, et la journée est comptée selon la politique
  de présence. Elle arrive ici dans l'heure qui suit la fin de sa journée ;
- **entrée manquante** ;
- **retard**, **départ anticipé**, **durée anormale** ;
- **travail de nuit** que le planning ne prévoit pas : un employé de jour venu la nuit,
  une équipe de nuit appelée un jour de repos. Une nuit prévue n'arrive jamais ici ;
- **retenue à décider** (selon la politique de présence de l'employé).

Deux gestes suffisent :

- **Corriger l'heure** directement dans la liste. Pour plusieurs lignes, cochez-les
  puis modifiez l'heure d'une seule : la valeur s'applique à toutes. Un pointage
  corrigé est réexaminé ; il quitte la liste s'il n'est plus en anomalie.
- **Marquer comme vu** quand le pointage est juste (mission, réunion…).

Les retenues se décident dans **Retenues à décider** : retenir, ou ne pas retenir.

**La vue Gantt des présences** suit la même règle : une présence sans sortie est verte
et « en cours » tant que l'employé est au travail. Elle ne passe au rouge, « sortie non
pointée », que si la sortie est vraiment oubliée.

**La carte « Absents »** du bandeau, en haut des présences, compte ceux qui étaient
attendus et ne sont pas venus. Le jour même, une équipe n'y entre qu'à son heure de début :
à 9 h, l'équipe de 14 h et celle de nuit ne sont pas absentes.

## 2. Un nouvel employé

1. Employés → Nouveau. Le **matricule** est attribué seul (unique par société).
2. Onglet Personnel : l'identité. Le **lieu de naissance** imprimé sur les documents suit la
   commune choisie ; tapé à la main (né à l'étranger), il ne bouge plus. **Profil complété**
   compte ce que les documents, les déclarations et la paie lisent pour cet employé : cliquez
   dessus pour voir ce qui manque. Un étranger a besoin du passeport et du permis de travail,
   pas de la carte d'identité.
3. Onglet contrat : type (CDI, CDD…), dates, salaire, horaire, **régime IRG**
   (cas général, travailleur handicapé, retraité).
4. Pointeuses → **À rattacher à un employé** : la personne enregistrée sur la
   pointeuse apparaît ici ; choisissez l'employé.

### Le même numéro n'est pas toujours la même personne

Deux pointeuses remplies séparément peuvent avoir chacune un numéro 55, pour deux
personnes. biodoo ne rattache donc rien tout seul : une personne connue d'une pointeuse
arrive dans **À rattacher à un employé**, avec son nom sur la pointeuse et, à côté,
l'employé qui a ce numéro dans Odoo. Comparez, puis choisissez. Ses pointages attendent :
aucun n'est perdu, ils entrent dans les présences dès le rattachement.

- C'est rattaché tout seul seulement si l'employé est **autorisé** sur cette pointeuse et
  si le nom lu dessus est le sien.
- Même numéro **et** même nom sur plusieurs pointeuses de la société : un seul
  rattachement suffit.
- Si le numéro est déjà à un autre employé, la personne en reçoit un nouveau.
- Autoriser un employé sur une pointeuse où son numéro est pris par quelqu'un d'autre
  est refusé : rattachez d'abord cette autre personne.
- **Pousser tous les employés** (page de la pointeuse) n'envoie que les employés de la
  société de cette pointeuse. Ceux dont le numéro y est déjà pris ne sont pas envoyés, et
  leurs noms s'affichent.
- Une pointeuse qui vient d'être approuvée donne d'abord la liste de ses personnes. En
  attendant, un bandeau orange le dit sur sa page, et aucun employé ne peut y être envoyé.
  Cela prend quelques minutes au plus si elle est branchée.
- **Supprimer** ou **Sync données**, sur la fiche de l'employé, laissent de côté les
  pointeuses où son numéro est à quelqu'un d'autre.

### Un numéro redonné à un autre

Karim part, un nouveau salarié reçoit son numéro. Rien de Karim ne passe au nouveau : ni
empreinte, ni visage, ni badge, ni pointage. Le nouveau doit poser son doigt. Si la
pointeuse renvoie plus tard de vieux pointages, ils restent à Karim. Le plus simple est
quand même de garder un numéro par personne et de ne pas le redonner.

### Des numéros différents pour chaque société

Dans la fiche de la société, onglet **Pointeuses**, choisissez par quoi commencent les
numéros : **1** pour la première société (10001, 10002…), **2** pour la deuxième (20001,
20002…). On sait alors à quelle société est un numéro en le lisant, et deux sociétés n'ont
jamais le même. Des chiffres seulement : la pointeuse n'accepte ni lettre ni tiret.

Le réglage sert aux nouveaux numéros. Ceux déjà donnés ne changent pas tout seuls.

### Un nouveau client : toute la liste d'un coup

Les pointeuses d'un nouveau client sont déjà remplies, chacune avec ses numéros. Importez
d'abord les employés, puis Pointeuses → **Renuméroter** (ou le bouton de la liste **À
rattacher à un employé**) :

1. Choisissez **Tout renuméroter** (il faut d'abord dire par quoi commencent les numéros de la
   société) ou **Seulement les doublons** (chacun garde son numéro, sauf si deux personnes ont
   le même), puis **Voir la liste**.
2. Chaque ligne montre le nom sur la pointeuse, l'ancien numéro, l'employé proposé et son
   nouveau numéro. En vert, le nom est le même. En orange, le nom ressemble : **vérifiez**,
   et changez l'employé au besoin. Rien n'a encore changé.
3. Cochez les bonnes lignes, puis **Donner les nouveaux numéros**. Pour ceux qui n'ont pas
   encore de fiche, **Créer aussi les employés qui manquent**.

Deux personnes du même nom sur deux pointeuses ne sont jamais créées toutes seules : c'est
peut-être la même, ou un homonyme. Choisissez l'employé vous-même.

### Quand le numéro change sur la pointeuse

La même personne peut avoir le 55 sur la pointeuse et un autre numéro dans Odoo. Au
rattachement, ou si vous changez le numéro sur sa fiche :

1. le nouveau numéro est créé, avec ses empreintes, son visage et son badge ;
2. la pointeuse les renvoie : c'est la preuve qu'elle les a gardés ;
3. alors seulement, l'ancien numéro est effacé.

Si la copie ne passe pas, l'ancien numéro reste et marche toujours. La fiche de l'employé
affiche « Ancien numéro encore sur : … ». Pointeuses → Utilisateurs des pointeuses, filtre
**Changement de numéro à finir** : cliquez **Recopier**, ou faites reposer le doigt.
Un code personnel tapé au clavier n'est jamais copié : redonnez-le à la personne.

L'ancien numéro reste en mémoire : un vieux pointage relu plus tard va à la bonne
personne, même si quelqu'un d'autre porte ce numéro depuis.

### Un salaire, un poste ou un horaire qui change : l'avenant

Sur la fiche de l'employé, en haut à droite, cliquez sur **+** et choisissez la date. L'avenant
s'ouvre avec l'employé, le contrat et la date déjà remplis. Choisissez le type, remplissez, puis
**Confirmer** (l'avenant peut s'imprimer) et **Appliquer au contrat**. Rien ne change avant
« Appliquer ». Le menu **Employés** → Avenants → Nouveau fait la même chose : cherchez le contrat
par le nom de l'employé ou par son numéro.

- Le changement vaut **à partir de la date d'effet**. Les jours d'avant gardent l'ancien
  salaire et l'ancien horaire. Vous pouvez donc appliquer en décembre un avenant de janvier.
- **Date au milieu du mois** : le salaire du mois est partagé entre l'ancien et le nouveau.
- **Date déjà passée** : si l'horaire change, les jours déjà travaillés sont recalculés. Un
  bulletin **validé ne change pas** : l'avenant cite les mois à régulariser.
- **Un autre changement est déjà prévu plus tard** : il reste, et l'avenant continue après
  lui. Une augmentation déjà prévue plus tard n'est pas remplacée.
- La date d'effet doit tomber pendant le contrat.
- **« Confirmer » refuse un avenant qui ne change rien** : aucune nouvelle valeur, ou celle que le
  contrat a déjà à cette date. Le message dit quoi remplir.

Le haut de la fiche montre ensuite une période par date, avec ce qui a changé : « 16 oct. 2026 ·
Horaire, Poste ». « Salaire » n'apparaît qu'à ceux qui peuvent le lire, et jamais le montant.

**Qui voit les salaires ?** Seul le droit **Employés : Administrateur**. Un RH avec le droit
« Gestionnaire : Gérer tous les employés » prépare les autres avenants, mais il ne voit pas ceux de
salaire : ni le montant, ni le motif, ni la pièce signée. Pour lui, « Modification de salaire »
n'est pas proposé. Le contrat imprimé, le renouvellement et la simulation de salaire suivent la
même règle.

Les **primes** et les **indemnités** (transport, panier) aussi, sur le contrat comme dans les primes
exceptionnelles. Quand ce RH change un poste ou un horaire, elles restent dans le contrat : il ne les
voit pas, mais il ne les efface pas. Il voit toujours les demandes de prêt. N'écrivez pas le montant
d'une prime dans le motif d'un avenant « Autre » : ce motif, lui, reste lisible.

**Lieu de travail, renouvellement, autre** : écrivez le motif, il est obligatoire. Une fois
l'avenant appliqué, la fiche s'ouvre à la bonne période, avec un message qui dit quoi y compléter
(l'adresse, la nouvelle date de fin…).

Sans contrat signé en cours à cette date, ou le premier jour du contrat, le **+** ouvre une
nouvelle période de la fiche, sans avenant.

Le numéro et le statut du contrat ne changent pas. Une période d'essai prolongée ou
confirmée l'est pour tout le contrat.

### Renouveler un contrat à durée déterminée

Sur le contrat, cliquez sur **Renouveler**. Choisissez la date de début, la durée et, s'il change,
le salaire. **Tout le reste est repris** tel qu'il est ce jour-là : poste, département, horaire,
primes, indemnités, mutuelle, jours et heures saisis à part, articles.

- **Le nouveau contrat a ses propres dates, son numéro et sa signature.** Il est « En attente
  signature » : imprimez-le, faites-le signer, puis cliquez sur **Signer le contrat**.
- **La paie suit les dates, pas la signature** : un contrat en brouillon ou en attente est payé. Le
  contrôle avant clôture cite ces contrats sous « Contrats payés mais pas encore signés ».
- **Un changement déjà prévu plus tard** reste prévu, et fait partie du nouveau contrat.
- **Avant la fin du contrat actuel** : laissez « Clôturer le contrat actuel » coché, il s'arrête la
  veille du nouveau.
- **Renouvelé en retard** : les jours déjà pointés depuis le début du nouveau contrat sont recalculés.

### Le numéro des contrats

Chaque contrat reçoit son numéro à la confirmation : « CTR-2026-00042 ». La forme se règle sur la
fiche de la société (préfixe, format, séparateur). Changer la forme ne touche pas aux numéros déjà
donnés, et le compte continue. Un numéro déjà porté par un contrat de la société est sauté.

### Les jours et heures du mois d'un contrat

Le salaire est divisé par ces nombres pour retenir une journée ou une heure d'absence. Ils sont
sur le contrat, onglet **Salaire**, et viennent **toujours du planning** : 22 jours pour 5 jours
par semaine, 26 pour 6. Le contrat écrit en toutes lettres « Une journée d'absence : salaire ÷
22 jours ».

- **Vous changez le planning** (le samedi en plus, par exemple) : tous ses contrats suivent. Le
  changement vaut aussi pour les mois dont la paie n'est pas validée ; un bandeau le rappelle
  pendant la saisie. Pour partir d'une date précise, créez un autre planning et faites un avenant.
- **Un accord particulier avec un salarié** : remplissez « Jours saisis à part » ou « Heures
  saisies à part ». Le contrat affiche alors « 24 jours saisis à part, le planning en donne
  22 ». Remettez 0 pour suivre de nouveau le planning.
- **Contrat sans planning** : les nombres réglés pour la société.

**Après la mise à jour**, un contrat peut avoir un ancien nombre différent de celui de son
planning. Menu **Employés** → Configuration → Algérie → **Jours et heures à vérifier** : la liste
montre les deux nombres, et ce que coûte une journée d'absence avec chacun. Cochez les contrats,
puis **Suivre le planning** ou **Garder l'ancien chiffre**. La paie de ces salariés ne peut pas
être validée avant ce choix. Un bulletin déjà validé ne change pas.

### L'horaire d'une équipe de nuit

Menu **Employés** → Configuration → Horaires de travail. Ouvrez l'horaire et activez
**Shift traversant minuit** : une nuit tient sur **une seule ligne**, dimanche 22:00 à 06:00.
Le jour de fin (lundi) s'affiche tout seul.

- **Horaire déjà saisi en deux lignes** (22:00 – 24:00, puis 00:00 – 06:00) : le bouton les
  réunit. Désactivez-le, et vous retrouvez vos deux lignes. Rien ne change avant
  « Enregistrer ».
- **Pause pendant la nuit** : trois lignes, avec leur vrai jour. Dimanche 22:00 – 02:00, puis
  lundi 02:00 – 03:00 avec la période « Pause », puis lundi 03:00 – 06:00. La colonne
  « Compte pour » rappelle que ces heures du lundi sont celles de la nuit de dimanche.
- **Congés** : la nuit de dimanche vaut 1 jour et 8 h, et la semaine 5 jours et 40 h. Une
  demi-journée est une moitié de la nuit. Le matin où finit la dernière nuit n'est pas un
  jour de congé.

Congés, pointages, retards, heures supplémentaires et paie sont les mêmes, en une ligne ou
en deux. Un horaire que vous ne touchez pas ne change pas, et un congé déjà accordé garde
sa durée.

## 3. Les demandes des salariés

Les demandes (congé, sortie, mission, prêt) suivent toujours le même circuit :
**le salarié soumet → son responsable approuve → les RH valident**. Seules les
RH valident. Un congé validé est créé dans Congés par le circuit normal d'Odoo ;
remettre la demande en brouillon refuse ce congé.

## 4. Les prestations

Chaque journée devient une **prestation** (travail, absence, congé, heures
supplémentaires…), calculée seule à partir du planning et des pointages. Si un
employé a un **bandeau rouge** « Prestations non recalculées » sur sa fiche, la
cause y est écrite (contrat manquant, horaire absent…) : corrigez-la, le calcul
de nuit réessaie.

**Quand commencent les heures supplémentaires ?**

- *Horaire de jour* : au-delà des heures prévues ce jour-là.
- *Équipe de nuit* : une nuit appartient au jour où elle commence. Celle du dimanche
  22 h au lundi 6 h est la journée du dimanche, même si le lundi est férié, si le mois
  change à minuit, ou si l'équipe passe de jour dès le lundi. Une pause pointée ne la
  coupe pas : la reprise de 3 h du matin reste au dimanche. Pour la
  saisir au planning, voir « L'horaire d'une équipe de nuit ».
- *Poste du soir* (14 h – 22 h, 15 h – 23 h, 16 h – 24 h) : resté jusqu'à 0 h 30, l'employé
  est encore dans la même journée, et les heures en plus comptent ce jour-là. Cela vaut
  jusqu'à 3 h après la fin du poste.
- *Poste qui commence à minuit* (0 h – 8 h) : arrivé à 23 h 48, l'employé est déjà dans la
  journée du lendemain. Les 12 minutes comptent ce jour-là, pas la veille.
- *Nuit travaillée un jour de repos* : l'employé de nuit appelé le vendredi est lu à ses
  heures habituelles. Du vendredi 22 h au samedi 6 h, c'est la journée du vendredi. Appelé
  en journée (8 h – 16 h), c'est une journée ordinaire.
- *Horaire flexible* : au-delà de la durée du jour (3 h pour 11 h faites sur 8 h). Tous
  les jours se valent, vendredi et samedi compris ; seul un férié est payé en entier.
- *Jour de repos ou férié* : dès la première heure.

Une heure refusée, ou pas encore approuvée, ne s'ajoute pas au travail normal : 11 h
faites pour 8 h prévues donnent 8 h de travail.

**Jours fériés** (Congés → Configuration → Jours fériés). Un nom et des dates
suffisent : le type de prestation « Jour férié » est déjà rempli. Changez-le seulement
pour un jour à payer autrement.

Un jour férié saisi, déplacé ou supprimé **après coup** refait seul les jours déjà passés :
heures sup., absences, prestations. Vos décisions restent. Présences → Configuration →
**Jours recalculés** montre qui est concerné, et les mois dont le bulletin était déjà
validé : ceux-là ne changent pas, ils se régularisent le mois suivant. Une ligne « À
faire » se termine seule ; « En erreur » attend votre clic sur « Relancer ».

**Heures supplémentaires : votre décision reste.** Un refus, un accord, une durée
corrigée ou un choix de compensation tient même si un pointage de la semaine est
corrigé ensuite. Deux nuances :

- des heures refusées le restent, même si le pointage en montre davantage ; un
  message le dit sur la présence ;
- quand un responsable approuve les heures sup., son accord vaut pour les heures
  qu'il a vues. S'il y en a plus après une correction, la ligne redevient « à
  approuver ».

**Récupérations : à partir de combien d'heures ?** Présences → Configuration →
Politiques de présence. Avec le forfait (« journée ou demi-journée »), deux seuils
règlent un jour de repos ou férié travaillé :

- **Pas de récupération en dessous de** : ces heures ne sont pas perdues, elles sont
  payées en heures supplémentaires, majoration comprise. 0 = pas de minimum ;
- **Journée entière à partir de** : entre les deux seuils, une demi-journée. Deux
  seuils égaux : jamais de demi-journée. Pour donner une journée dès une heure
  travaillée le vendredi, mettez 1 h aux deux.

La politique affiche la règle en une phrase. Votre choix sur une ligne d'heures sup.
(colonne « Compensation ») passe toujours avant. Un repos déjà pris ou payé ne bouge
pas si vous changez un seuil. Si les heures sup. passent par un responsable, le repos
n'apparaît qu'après son accord.

## 5. Les alertes qui arrivent seules

Dans vos activités (cloche en haut de l'écran) :

- **Fin de période d'essai** (7 jours avant) ;
- **Fin de CDD** (30 jours avant) puis **CDD échu sans décision** ;
- **Pointeuse hors ligne** (plus de 30 minutes) pour le gestionnaire des pointeuses.

## 6. La fin de mois (gestionnaire de paie)

1. Paie → Lots → le lot du mois → **Contrôle avant clôture**.
2. Les points **bloquants** (prestations en conflit, contrat sans structure,
   bulletin non calculé) doivent être corrigés ; les points **à vérifier**
   (salarié sans bulletin, sans compte bancaire, sans NSS, sans NIN) méritent un regard.
   **Saisir les NIN manquants** ouvre la liste de ces salariés, à remplir ligne par ligne ;
   la 301 bis a le même bouton. Le NIN se saisit aussi sur la fiche, onglet Personnel.
3. Les totaux à déclarer s'affichent : **IRG (G50)**, **CNAS** parts salariale et
   patronale, net à virer.
4. **Préparer le virement** : fichier CSV (matricule, nom, compte, net).
5. **Valider le lot** : les bulletins ne bougent plus. Une correction de
   pointage après clôture se traite le mois suivant.

**Vous corrigez une présence en cours de mois ?** Avec le recalcul automatique, le
bulletin en brouillon suit : entrée ou sortie changée, présence supprimée ou déplacée
dans un autre mois, pause saisie, heure sup. accordée ou refusée. Le mois apparaît dans
Paie → « Recalculs de paie ». Si son bulletin est déjà validé, il ne change pas : la
ligne passe en erreur et le dit.

Il suit aussi quand une **prestation** change après le calcul : retenue décidée ou
abandonnée, jour férié ajouté, prestation corrigée à la main.

**« Les prestations ont changé depuis le calcul ».** Un bulletin dont le net n'est plus à
jour porte ce bandeau et ne se confirme pas ; le contrôle avant clôture le cite. Cliquez
sur « Charger prestations » puis « Calculer le bulletin », ou, dans le lot, sur
« Préparer tous les bulletins ». Vérifiez le net, puis confirmez. Un bulletin calculé avant
la mise à jour qui apporte ce contrôle n'est pas surveillé tant qu'il n'est pas recalculé.

**« Le planning ou les jours du contrat ont changé depuis le calcul ».** Même principe : le
salaire a été divisé par un nombre qui n'est plus le bon. Recalculez, vérifiez le net, puis
confirmez. Le bulletin garde le nombre qui a servi (« 22 jours, 173,33 h »).

**« Jours et heures du mois à vérifier ».** Ce point bloquant n'arrive qu'après la mise à jour.
**Vérifier les jours et heures** ouvre la liste des contrats de ce lot ; voir « Les jours et
heures du mois d'un contrat », au chapitre 2.

**Les états à imprimer** (Présences → Contrôle des pointages) :

- **Tableau des absences** : tous les employés sur une période, puis « Imprimer
  (PDF) ». La feuille porte la société, la période, le tableau, et la liste des jours
  d'absence et de congé de chacun ;
- **Rapport présence** d'un employé : sa feuille de présence, jour par jour.

**Écart d'heures.** La feuille de présence et la page Assiduité de l'employé donnent le
même chiffre : heures faites moins heures dues. La journée en cours n'y compte pas
encore. Rien n'est dû un jour de repos, férié ou de congé : y travailler compte en plus.

Pour comprendre un montant d'IRG : onglet **Détail IRG** du bulletin (tranches,
abattement, lissage).

## 7. Le Ramadan

Présences → Configuration → **Horaires de Ramadan** → Nouveau.

1. Indiquez le **premier jour**. Le dernier se remplit seul : 30 jours, puis la veille de
   l'Aïd dès qu'il est annoncé. Puis l'horaire : le même pour tous, ou un pour les hommes
   et un pour les femmes.
2. Vérifiez les **plannings concernés**. Les plannings de jour sont cochés d'office ;
   ceux qui restent à leur horaire normal (équipes, nuit) sont cités en haut. Ils
   peuvent avoir leur propre période, avec un autre horaire.
3. Lisez l'onglet **Horaire obtenu** : planning par planning et jour par jour, c'est
   l'horaire qui sera appliqué. Puis enregistrez.

**Ce qui change pendant ces dates.** Retards, départs anticipés, absences, heures
supplémentaires et paie suivent l'horaire réduit. Un jour travaillé devient un seul
créneau, sans pause déjeuner. Un jour de repos reste un jour de repos. Une
demi-journée garde sa durée : 8 h – 12 h devient 9 h – 13 h, 13 h – 17 h devient
12 h – 16 h (pour un horaire de 9 h à 16 h).

**Ce qui ne change pas.** Le salaire de base et le taux horaire. Une journée d'absence
coûte une journée, une journée de récupération vaut une journée normale — la même
chose pour une femme et pour un homme.

**Un autre horaire pour quelques employés** (gardiens, accueil, équipe du soir) : onglet
**Groupes à horaire séparé**. Donnez un nom au groupe, choisissez les employés, puis leurs
heures. L'horaire du groupe l'emporte, quels que soient leur planning et leur sexe. Un
employé n'est que dans un groupe à la fois.

**L'annonce officielle.** Le premier jour du Ramadan, puis l'Aïd, arrivent dans biodoo
dans le quart d'heure qui suit leur annonce, si le serveur de pointage a Internet :

- une date dont la case **suit l'annonce** est cochée prend la date officielle ;
- **une date que vous avez saisie n'est jamais remplacée.** Si elle est différente, un
  bandeau et une activité vous le disent. « Prendre les dates annoncées » la corrige ;
- les **jours fériés de l'Aïd** sont créés, 2 ou 3 selon l'annonce. Votre société en donne
  un autre nombre ? « Voir ou modifier », puis changez la date de fin : ce férié est alors
  le vôtre et ne bouge plus. Un férié que vous aviez déjà saisi est gardé ;
- si vous n'aviez rien préparé, une période **À vérifier** est créée avec les horaires et
  les groupes de l'an dernier. Elle n'a aucun effet tant que vous ne cliquez pas sur
  « Appliquer cette période ». Supprimée, elle n'est pas recréée.

Sans annonce reçue, corrigez vous-même le dernier jour quand il est connu. Le lendemain,
l'horaire normal revient seul : il n'y a rien à désactiver.

**L'année suivante**, attendez l'annonce, ou dupliquez la période : les dates proposées
sont estimées et suivront l'annonce. Vérifiez les horaires, puis « Appliquer cette
période ».

**Une période saisie ou corrigée en retard** (dates, horaire ou groupe) refait les jours déjà passés :

- les retenues automatiques sont recalculées ;
- vos décisions restent. Si l'une d'elles n'a plus d'objet (un départ anticipé qui n'en
  est plus un), elle apparaît dans « Retenues à décider », filtre **À revoir** :
  retirez-la ou gardez-la. Un écart que vous aviez toléré n'est pas signalé : il ne
  coûte rien à l'employé ;
- un bulletin déjà validé n'est pas modifié. La période liste les employés concernés,
  pour une régularisation le mois suivant ;
- si le recalcul automatique de la paie est désactivé, l'écran vous le rappelle :
  relancez vous-même le calcul des bulletins en brouillon.

**Cas particuliers.**

- *Sexe non renseigné* : l'employé suit l'horaire des hommes, et l'écran de la période
  le cite. Dès que sa fiche est complétée, ses jours sont refaits.
- *Horaires flexibles* : toujours ni retard ni absence ; les heures supplémentaires
  commencent après la durée de l'horaire de Ramadan.
- *Équipe de nuit* : elle garde ses heures, sauf si l'horaire de la période passe
  minuit (20 h – 2 h par exemple).

**Limite connue : le « Checkout automatique » d'Odoo** (Présences → Configuration →
Paramètres). Il ferme une présence oubliée quand la durée prévue au planning, plus
la tolérance, est dépassée. Il compte la durée normale du planning, pas celle du
Ramadan : l'oubli est donc fermé un peu plus tard. Pensez à corriger l'heure dans
« À corriger ».

**Vous utilisiez l'ancien « Mode Ramadan » du planning ?** À l'installation, ses
horaires sont repris dans une période **À vérifier**, sans effet tant que vous ne
l'avez pas appliquée, et l'ancien mode est coupé. Les heures normales des plannings
ne changent pas. L'ancien module peut ensuite être désinstallé.
