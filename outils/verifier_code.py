#!/usr/bin/env python3
"""Contrôles automatiques du code biodoo (règles de CONTRIBUTING.md).

Échoue (code 1) si une règle est enfreinte hors des exceptions déclarées :

  R1  `except Exception` / `except:` qui avale l'erreur : le bloc doit
      relancer (`raise`), ou journaliser (`_logger.`) ET le dire à
      l'utilisateur ou au RH (message, notification, champ d'erreur).
      Un `# biodoo: except-ok <raison>` sur la ligne `except` le justifie.
  R2  `date.today()`, `datetime.now()`, `datetime.today()` : interdits hors
      de l'utilitaire de fuseau. Utiliser `fields.Date.context_today`,
      `fields.Datetime.now()` (UTC) ou l'utilitaire `hr_dz_base.tools.dztime`.
      `# biodoo: time-ok <raison>` le justifie.
  R3  `str(e)` / `str(exc)` renvoyé à l'utilisateur dans un contrôleur.
  R4  (retirée) Les codes de toutes les règles de la structure valent 0
      avant le calcul (hr.payslip._get_baselocaldict, l10n_dz_hr_payroll) :
      lire TRANSPORT quand l'option est coupée donne 0, prouvé par le test
      test_options_off_compute.
  R5  `except` dans le code Python d'une règle salariale (XML) : une erreur
      de règle doit arrêter le calcul, jamais changer le montant en silence.

  R6  Terme interdit dans un texte visible : menus, actions, vues et données
      (XML), libellés, aides, titres et messages (Python). Le glossaire
      (docs/glossaire.md) fixe un mot par notion ; les restes d'anglais
      (« device », « slot »…) et le double sens d'« anomalie » pour les
      retenues sont refusés. Un champ sans libellé n'est pas vu ici : Odoo lui
      fabrique un nom anglais, refusé par zkteco_connector/tests/test_vocabulaire.py.

  R7  Fenêtre ouverte par le code (`ir.actions.act_window`) sans `name` : Odoo lui
      met alors son propre nom, « Odoo », en titre (défaut D36).

  R8  Texte et balises HTML mélangés sans protection (défaut D83). Un message ou
      une note s'écrit `Markup('… <b>%s</b>') % valeur` : sans `Markup`, Odoo
      montre les balises (message) ou garde celles que l'employé a tapées
      (note d'activité). `Markup('…' % valeur)` ne protège rien : la valeur est
      déjà mélangée. Un tableau calculé dans un champ `…_html` peut rester une
      chaîne, si les noms y passent par `escape()`.
      `# biodoo: html-ok <raison>` le justifie.

Usage : python3 outils/verifier_code.py [dossier du dépôt…]
"""
import ast
import os
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
BASE = HERE.parent                                  # odooVx/odoo19
# Ce dépôt, quel que soit le nom de son dossier, et son voisin. D'autres dossiers
# (branche rangée ailleurs) : les donner en arguments.
ROOTS = [Path(arg).resolve() for arg in sys.argv[1:] if not arg.startswith('--')] or [
    HERE, BASE / 'biodoo_payroll_dz']
EXCLUDED = {'payroll', 'web_enterprise', 'web_map', 'ai', 'ai_fields', 'bridge',
            'contrat_recurence', '__pycache__', 'outils', 'node_modules'}
TIME_UTIL = {'dztime.py'}


def python_files():
    for root in ROOTS:
        for path in root.rglob('*.py'):
            parts = set(path.relative_to(root).parts)
            if parts & EXCLUDED or 'tests' in parts:
                continue
            yield path


def _handler_text(lines, handler):
    end = getattr(handler, 'end_lineno', handler.lineno)
    return '\n'.join(lines[handler.lineno - 1:end])


def check_r1(path, tree, lines):
    issues = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.ExceptHandler):
            continue
        broad = node.type is None or (
            isinstance(node.type, ast.Name) and node.type.id in ('Exception', 'BaseException'))
        if not broad:
            continue
        if 'biodoo: except-ok' in lines[node.lineno - 1]:
            continue
        body = _handler_text(lines, node)
        reraises = any(isinstance(n, ast.Raise) for n in ast.walk(node))
        logs = '_logger.' in body or 'logger.' in body
        tells = re.search(r"message_post|notification|_notify|UserError|ValidationError|"
                          r"\b\w*error\w*\s*=|\berror\b|last_error|'error'|\"error\"", body)
        if reraises or (logs and tells):
            continue
        issues.append((node.lineno, 'R1 exception avalée'))
    return issues


def check_r2(path, lines):
    if path.name in TIME_UTIL:
        return []
    issues = []
    for i, line in enumerate(lines, 1):
        code = line.split('#', 1)[0]
        if re.search(r'\b(date\.today|datetime\.now|datetime\.today)\(\)', code) \
                and 'biodoo: time-ok' not in line:
            issues.append((i, 'R2 date/heure sans fuseau'))
    return issues


def check_r3(path, lines):
    if 'controllers' not in path.parts:
        return []
    return [(i, 'R3 erreur technique renvoyée à l\'utilisateur')
            for i, line in enumerate(lines, 1)
            if re.search(r"\bstr\((e|exc|err|error)\)", line) and '_logger' not in line]


def check_r4():
    issues = []
    for root in ROOTS:
        for path in list(root.rglob('*salary_rule*.xml')) + list(root.rglob('*prime_salary_rules*.xml')) + list(root.rglob('*loan_data*.xml')):
            text = path.read_text(encoding='utf-8')
            for m in re.finditer(r'<field name="amount_python_compute">(.*?)</field>', text, re.S):
                code = m.group(1)
                if re.search(r'\bexcept\b', code):
                    issues.append((path, text[:m.start()].count('\n') + 1, 'R5 except dans une règle salariale'))
    return issues


# (motif, raison) — cherchés dans les attributs name="…"/string="…" et les
# <field name="name"> des fichiers XML de vues et de menus.
FORBIDDEN_TERMS = [
    (r'\bDevices?\b', 'dire « pointeuse »'),
    (r'\bUsers? device\b', 'dire « utilisateurs des pointeuses »'),
    (r'\bà mapper\b', 'dire « à rattacher »'),
    (r'Anomalies à traiter', 'les retenues sont des « retenues », pas des anomalies'),
    (r'Déductions à valider', 'dire « retenues à décider »'),
    (r'\b(Never|Just now|Subscriptions|Disconnected)\b', 'texte anglais'),
]

# Cherchés dans tout le texte affiché (vues, données, Python), majuscules ou non.
# Les noms techniques n'y répondent pas : `device_id`, `zkteco.device`, `%(device)s`.
FORBIDDEN_WORDS = [
    (re.compile(r'(?<![\w./(-])(devices?)(?![\w/)-]|\.\w)', re.I),
     "dire « pointeuse » (« terminal » pour le contrôle d'accès)"),
    (re.compile(r'(?<![\w./(-])(slots?)(?![\w/)-]|\.\w)', re.I), 'dire « créneau de licence »'),
    (re.compile(r'\bmapp(er|é|és|ée|ées|ez)\b', re.I), 'dire « rattacher »'),
    (re.compile(r'(?<![\w./(-])(templates?)(?![\w/)-]|\.\w)', re.I), 'dire « empreinte », « visage » ou « biométrie »'),
    (re.compile(r'\bsas\b'), 'dire « à rattacher » ou « en attente »'),
    (re.compile(r'\benrollments?\b', re.I), 'dire « enregistrement du visage » ou « enrôlement »'),
    # Français sans accents : le mot seul suffit à reconnaître la faute.
    (re.compile(r'\b(civilite|identite|securite|societes?|priorites?|activites?|qualite|anciennete|'
                r'delivree?s?|declaree?s?|declares? a|declares cnas|scolarisee?s?|handicapee?s?|'
                r'resili(e|er|ee|ation)|employes?|genere[re]?|generation|separateur|definissent|expires|'
                r'periodes?|numeros?|departements?|algerie|categorie|preavis|enfants a charge|etes-vous)\b', re.I),
     'accents manquants'),
]
SHOWN_ATTRIBUTES = r'(?:string|title|confirm|placeholder|help|alt|aria-label)="([^"]*)"'
SHOWN_CALLS = {'_', '_lt', 'UserError', 'ValidationError', 'AccessError', '_notif'}
SHOWN_KEYS = {'string', 'help', 'title', 'message', 'name', 'summary', '_description'}


# Noms techniques cités dans un texte : %(employee)s, [[civilite]], {name}, hr.employee.form
TECHNICAL = re.compile(r'%\(\w+\)s|\[\[\w+\]\]|\{\w+\}|\b\w+(?:\.\w+)+\b')
# Clauses types du contrat imprimé : texte juridique, corrigé à part avec l'accord du porteur.
UNACCENTED_FILES = {'hr_contract_article_data.xml'}


def _word_issues(text):
    text = TECHNICAL.sub(' ', text)
    return ['R6 terme interdit « %s » : %s' % (' '.join(text.split())[:80], why)
            for pattern, why in FORBIDDEN_WORDS if pattern.search(text)]


def _texts(node):
    """Les morceaux de texte d'une expression (f-string, « + », « % » compris)."""
    return [(n.lineno, n.value) for n in ast.walk(node)
            if isinstance(n, ast.Constant) and isinstance(n.value, str)]


def check_r6_python(tree):
    shown = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            name = getattr(node.func, 'id', getattr(node.func, 'attr', ''))
            if name in SHOWN_CALLS:
                shown += [text for arg in node.args for text in _texts(arg)]
            if name == 'Constraint' and len(node.args) > 1:
                shown += _texts(node.args[1])
            shown += [text for kw in node.keywords if kw.arg in SHOWN_KEYS for text in _texts(kw.value)]
        elif isinstance(node, ast.Dict):
            shown += [text for key, value in zip(node.keys, node.values)
                      if isinstance(key, ast.Constant) and key.value in SHOWN_KEYS for text in _texts(value)]
        elif isinstance(node, ast.Assign) and getattr(node.targets[0], 'id', '') in SHOWN_KEYS:
            shown += _texts(node.value)
        elif isinstance(node, ast.Tuple) and len(node.elts) == 2 and all(
                isinstance(e, ast.Constant) and isinstance(e.value, str) for e in node.elts):
            shown += _texts(node.elts[1])       # choix d'une liste : (valeur, libellé)
    return sorted({(line, msg) for line, text in shown for msg in _word_issues(text)})


def check_r7(tree):
    issues = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Dict):
            values = {key.value: value for key, value in zip(node.keys, node.values) if isinstance(key, ast.Constant)}
            if getattr(values.get('type'), 'value', None) == 'ir.actions.act_window' and 'name' not in values:
                issues.append((node.lineno, 'R7 fenêtre sans nom : son titre serait « Odoo »'))
    return issues


TAG = re.compile(r'</?(?:a|b|br|code|div|em|h[1-6]|hr|i|img|li|ol|p|small|span|strong|table|tbody|td|th|thead|tr|u|ul)'
                 r'(?:\s[^<>]*)?/?>', re.I)
SAFE = {'Markup', 'escape', 'html_escape'}
TYPED = {'name', 'display_name', 'reason', 'description', 'note', 'notes', 'message'}


def _called(node):
    func = node.func if isinstance(node, ast.Call) else None
    return getattr(func, 'attr', getattr(func, 'id', ''))


def _mixes(node):
    """Une valeur est-elle glissée dans ce texte (%, +, format, f-string) ?"""
    return any(isinstance(n, ast.FormattedValue) or _called(n) == 'format'
               or isinstance(n, ast.BinOp) and isinstance(n.op, (ast.Mod, ast.Add))
               and not isinstance(n.right, (ast.Constant, ast.JoinedStr)) for n in ast.walk(node))


def check_r8(tree, lines):
    issues = set()

    def visit(node, safe, builds_html, slipped=False):
        called = _called(node)
        if called == 'Markup' and node.args and _mixes(node.args[0]):
            issues.add((node.lineno, 'R8 valeur mélangée avant Markup : écrire Markup(texte) % valeur'))
        if isinstance(node, ast.FunctionDef):
            builds_html = any(isinstance(n, ast.Attribute) and isinstance(n.ctx, ast.Store)
                              and n.attr.endswith('_html') for n in ast.walk(node))
        slipped = slipped or isinstance(node, ast.FormattedValue)
        if builds_html and slipped and not safe and isinstance(node, ast.Attribute) and node.attr in TYPED:
            issues.add((node.lineno, 'R8 nom affiché en HTML sans escape()'))
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and not (safe or builds_html):
            tag = TAG.search(node.value)
            if tag:
                issues.add((node.lineno, 'R8 balises sans Markup : %s' % tag.group()))
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant):
            return                                  # documentation
        for child in ast.iter_child_nodes(node):
            # Dans un tableau « …_html », seuls les textes glissés dans une chaîne comptent.
            visit(child, safe or called in SAFE, builds_html, slipped)

    visit(tree, False, False)
    return sorted(i for i in issues if 'biodoo: html-ok' not in lines[i[0] - 1])


def check_r6_xml(text):
    blank = lambda match: re.sub(r'[^\n]', ' ', match.group())
    text = re.sub(r'<!--.*?-->', blank, text, flags=re.S)
    shown = [(m.start(1), m.group(1)) for m in re.finditer(SHOWN_ATTRIBUTES, text)]
    shown += [(m.start(1), m.group(1)) for m in re.finditer(r'>([^<>]*\w[^<>]*)<', text)]
    return [(text[:start].count('\n') + 1, msg) for start, label in shown for msg in _word_issues(label)]


def check_r6():
    issues = []
    for root in ROOTS:
        for path in [*root.rglob('views/*.xml'), *root.rglob('static/src/**/*.xml'),
                     *root.rglob('data/*.xml'), *root.rglob('report*/*.xml')]:
            if any(part in EXCLUDED for part in path.parts):
                continue
            issues += [(path, line, msg) for line, msg in check_r6_xml(path.read_text(encoding='utf-8'))
                       if not (path.name in UNACCENTED_FILES and msg.endswith('accents manquants'))]
            for i, line in enumerate(path.read_text(encoding='utf-8').splitlines(), 1):
                labels = re.findall(r'(?:\bname|\bstring|\btitle)="([^"]*)"', line) + \
                    re.findall(r'<field name="name">([^<]*)</field>', line) + \
                    re.findall(r'>([^<>{}]*[A-Za-zÀ-ÿ][^<>{}]*)<', line)
                for label in labels:
                    for pattern, why in FORBIDDEN_TERMS:
                        if re.search(pattern, label):
                            issues.append((path, i, 'R6 terme interdit « %s » : %s' % (label.strip(), why)))
    return issues


def main():
    issues = []
    missing = [str(root) for root in ROOTS if not any(root.glob('*/__manifest__.py'))]
    if missing:                                     # « Total : 0 » sur un dossier vide ne prouve rien
        print('Aucun module trouvé dans : %s' % ', '.join(missing))
        return 2
    for path in python_files():
        text = path.read_text(encoding='utf-8')
        lines = text.splitlines()
        try:
            tree = ast.parse(text)
        except SyntaxError as exc:
            issues.append((path, exc.lineno or 0, 'syntaxe : %s' % exc.msg))
            continue
        for line, msg in check_r1(path, tree, lines) + check_r2(path, lines) + check_r3(path, lines) + \
                check_r6_python(tree) + check_r7(tree) + check_r8(tree, lines):
            issues.append((path, line, msg))
    issues += check_r4()
    issues += check_r6()
    for path, line, msg in sorted(issues, key=lambda i: (str(i[0]), i[1])):
        print('%s:%s: %s' % (os.path.relpath(path, BASE), line, msg))
    counts = {}
    for _p, _l, msg in issues:
        counts[msg.split()[0]] = counts.get(msg.split()[0], 0) + 1
    print('\nTotal : %d (%s)' % (len(issues), ', '.join('%s=%d' % kv for kv in sorted(counts.items())) or 'aucune'))
    return 1 if issues else 0


if __name__ == '__main__':
    sys.exit(main())
