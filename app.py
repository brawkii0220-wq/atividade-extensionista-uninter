"""Sistema de Vendas para lojas físicas com vitrine virtual.

Atividade Extensionista - UNINTER - CST em Análise e Desenvolvimento de Sistemas
Autor: Bruno Henrique Nonato Gonçalves (RU 4919651)
ODS 9 - Indústria, inovação e infraestrutura
"""
import csv
import io
import os
import secrets
import sqlite3
from datetime import datetime
from functools import wraps

from flask import (Flask, Response, abort, flash, g, redirect, render_template,
                   request, session, url_for)
from werkzeug.security import check_password_hash, generate_password_hash

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.environ.get("VENDAS_DB", os.path.join(BASE_DIR, "vendas.db"))

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY") or secrets.token_hex(32)

STATUS_ENTREGA = {
    "pendente": "Pendente",
    "em_preparo": "Em preparo",
    "saiu": "Saiu para entrega",
    "entregue": "Entregue / retirado",
    "cancelado": "Cancelado",
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS colaboradores (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    nome TEXT NOT NULL,
    usuario TEXT NOT NULL UNIQUE,
    senha_hash TEXT NOT NULL,
    perfil TEXT NOT NULL DEFAULT 'vendedor' CHECK (perfil IN ('admin','vendedor')),
    ativo INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS pecas (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    codigo TEXT NOT NULL UNIQUE,
    nome TEXT NOT NULL,
    descricao TEXT DEFAULT '',
    categoria TEXT DEFAULT '',
    preco REAL NOT NULL CHECK (preco >= 0),
    estoque INTEGER NOT NULL DEFAULT 0 CHECK (estoque >= 0),
    estoque_min INTEGER NOT NULL DEFAULT 0,
    publicado INTEGER NOT NULL DEFAULT 1,
    ativo INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS movimentos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    peca_id INTEGER NOT NULL REFERENCES pecas(id),
    tipo TEXT NOT NULL,
    quantidade INTEGER NOT NULL,
    motivo TEXT DEFAULT '',
    colaborador TEXT DEFAULT '',
    data TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS vendas (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    data TEXT NOT NULL,
    canal TEXT NOT NULL CHECK (canal IN ('loja','virtual')),
    colaborador_id INTEGER REFERENCES colaboradores(id),
    cliente_nome TEXT DEFAULT '',
    cliente_tel TEXT DEFAULT '',
    forma_pgto TEXT DEFAULT '',
    entrega INTEGER NOT NULL DEFAULT 0,
    endereco TEXT DEFAULT '',
    taxa_entrega REAL NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'pendente',
    total REAL NOT NULL,
    codigo_acompanhamento TEXT NOT NULL UNIQUE
);
CREATE TABLE IF NOT EXISTS itens_venda (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    venda_id INTEGER NOT NULL REFERENCES vendas(id),
    peca_id INTEGER NOT NULL REFERENCES pecas(id),
    quantidade INTEGER NOT NULL CHECK (quantidade > 0),
    preco_unit REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS historico (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    data TEXT NOT NULL,
    colaborador TEXT NOT NULL,
    acao TEXT NOT NULL,
    detalhe TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS acessos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    data TEXT NOT NULL,
    usuario TEXT NOT NULL,
    evento TEXT NOT NULL,
    ip TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS feedbacks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    data TEXT NOT NULL,
    nome TEXT NOT NULL,
    perfil TEXT DEFAULT '',
    nota INTEGER NOT NULL CHECK (nota BETWEEN 1 AND 5),
    comentario TEXT DEFAULT ''
);
"""


# ---------------------------------------------------------------- banco
def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(DB_PATH)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")
    return g.db


@app.teardown_appcontext
def close_db(_exc):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_db():
    db = sqlite3.connect(DB_PATH)
    db.executescript(SCHEMA)
    if db.execute("SELECT COUNT(*) FROM colaboradores").fetchone()[0] == 0:
        senha = os.environ.get("ADMIN_PASSWORD", "admin123")
        db.execute(
            "INSERT INTO colaboradores (nome, usuario, senha_hash, perfil) VALUES (?,?,?,?)",
            ("Administrador", "admin", generate_password_hash(senha), "admin"),
        )
    db.commit()
    db.close()


def agora():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def log_historico(acao, detalhe=""):
    quem = session.get("nome", "Cliente (vitrine)")
    get_db().execute(
        "INSERT INTO historico (data, colaborador, acao, detalhe) VALUES (?,?,?,?)",
        (agora(), quem, acao, detalhe),
    )


def log_acesso(usuario, evento):
    get_db().execute(
        "INSERT INTO acessos (data, usuario, evento, ip) VALUES (?,?,?,?)",
        (agora(), usuario, evento, request.remote_addr or ""),
    )


# ---------------------------------------------------------------- auth
def login_required(admin=False):
    def deco(fn):
        @wraps(fn)
        def wrapper(*a, **kw):
            if "uid" not in session:
                return redirect(url_for("login", next=request.path))
            if admin and session.get("perfil") != "admin":
                flash("Esta área é restrita ao administrador.", "erro")
                return redirect(url_for("painel"))
            return fn(*a, **kw)
        return wrapper
    return deco


@app.template_filter("brl")
def brl(v):
    return "R$ " + f"{(v or 0):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


@app.template_filter("dt")
def dt(v):
    try:
        return datetime.strptime(v, "%Y-%m-%d %H:%M:%S").strftime("%d/%m/%Y %H:%M")
    except (TypeError, ValueError):
        return v or ""


@app.context_processor
def inject():
    cart = session.get("cart", {})
    return {"cart_count": sum(cart.values()), "STATUS": STATUS_ENTREGA}


def to_float(txt, default=0.0):
    try:
        return float(str(txt).replace(",", "."))
    except (TypeError, ValueError):
        return default


def to_int(txt, default=0):
    try:
        return int(txt)
    except (TypeError, ValueError):
        return default


# ---------------------------------------------------------------- vendas (núcleo)
def criar_venda(itens, canal, colaborador_id=None, cliente_nome="", cliente_tel="",
                forma_pgto="", entrega=False, endereco="", taxa=0.0):
    """Cria a venda de forma atômica: valida estoque, baixa e registra movimentos."""
    db = get_db()
    if not itens:
        raise ValueError("Adicione ao menos um item.")
    if entrega and not endereco.strip():
        raise ValueError("Informe o endereço para entrega.")
    try:
        db.execute("BEGIN IMMEDIATE")
        total = 0.0
        linhas = []
        for peca_id, qtd in itens:
            p = db.execute("SELECT * FROM pecas WHERE id=? AND ativo=1", (peca_id,)).fetchone()
            if not p:
                raise ValueError("Peça não encontrada.")
            if qtd <= 0:
                raise ValueError("Quantidade inválida.")
            if p["estoque"] < qtd:
                raise ValueError(f"Estoque insuficiente de '{p['nome']}' (disponível: {p['estoque']}).")
            linhas.append((p, qtd))
            total += p["preco"] * qtd
        total += taxa if entrega else 0.0
        codigo = secrets.token_hex(3).upper()
        status = "entregue" if (canal == "loja" and not entrega) else "pendente"
        cur = db.execute(
            """INSERT INTO vendas (data, canal, colaborador_id, cliente_nome, cliente_tel,
               forma_pgto, entrega, endereco, taxa_entrega, status, total, codigo_acompanhamento)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
            (agora(), canal, colaborador_id, cliente_nome.strip(), cliente_tel.strip(),
             forma_pgto, 1 if entrega else 0, endereco.strip(), taxa if entrega else 0.0,
             status, total, codigo),
        )
        vid = cur.lastrowid
        quem = session.get("nome", "Cliente (vitrine)")
        for p, qtd in linhas:
            db.execute("INSERT INTO itens_venda (venda_id, peca_id, quantidade, preco_unit) VALUES (?,?,?,?)",
                       (vid, p["id"], qtd, p["preco"]))
            db.execute("UPDATE pecas SET estoque = estoque - ? WHERE id=?", (qtd, p["id"]))
            db.execute("INSERT INTO movimentos (peca_id, tipo, quantidade, motivo, colaborador, data) VALUES (?,?,?,?,?,?)",
                       (p["id"], "saida", qtd, f"Venda #{vid}", quem, agora()))
        db.execute("INSERT INTO historico (data, colaborador, acao, detalhe) VALUES (?,?,?,?)",
                   (agora(), quem, "Venda registrada", f"Venda #{vid} ({canal}) - total {total:.2f}"))
        db.commit()
        return vid, codigo
    except Exception:
        db.rollback()
        raise


def cancelar_venda(venda_id):
    db = get_db()
    try:
        db.execute("BEGIN IMMEDIATE")
        v = db.execute("SELECT * FROM vendas WHERE id=?", (venda_id,)).fetchone()
        if not v or v["status"] == "cancelado":
            raise ValueError("Venda inexistente ou já cancelada.")
        quem = session.get("nome", "Sistema")
        for it in db.execute("SELECT * FROM itens_venda WHERE venda_id=?", (venda_id,)).fetchall():
            db.execute("UPDATE pecas SET estoque = estoque + ? WHERE id=?", (it["quantidade"], it["peca_id"]))
            db.execute("INSERT INTO movimentos (peca_id, tipo, quantidade, motivo, colaborador, data) VALUES (?,?,?,?,?,?)",
                       (it["peca_id"], "entrada", it["quantidade"], f"Cancelamento venda #{venda_id}", quem, agora()))
        db.execute("UPDATE vendas SET status='cancelado' WHERE id=?", (venda_id,))
        db.execute("INSERT INTO historico (data, colaborador, acao, detalhe) VALUES (?,?,?,?)",
                   (agora(), quem, "Venda cancelada", f"Venda #{venda_id}"))
        db.commit()
    except Exception:
        db.rollback()
        raise


# ---------------------------------------------------------------- vitrine pública
@app.route("/")
def vitrine():
    q = request.args.get("q", "").strip()
    cat = request.args.get("cat", "").strip()
    sql = "SELECT * FROM pecas WHERE ativo=1 AND publicado=1"
    args = []
    if q:
        sql += " AND (nome LIKE ? OR descricao LIKE ?)"
        args += [f"%{q}%"] * 2
    if cat:
        sql += " AND categoria=?"
        args.append(cat)
    pecas = get_db().execute(sql + " ORDER BY nome", args).fetchall()
    cats = [r[0] for r in get_db().execute(
        "SELECT DISTINCT categoria FROM pecas WHERE ativo=1 AND publicado=1 AND categoria<>'' ORDER BY 1")]
    return render_template("vitrine.html", pecas=pecas, cats=cats, q=q, cat=cat)


@app.post("/carrinho/add/<int:pid>")
def carrinho_add(pid):
    p = get_db().execute("SELECT * FROM pecas WHERE id=? AND ativo=1 AND publicado=1", (pid,)).fetchone()
    if not p:
        abort(404)
    qtd = max(1, to_int(request.form.get("qtd"), 1))
    cart = session.get("cart", {})
    novo = cart.get(str(pid), 0) + qtd
    if novo > p["estoque"]:
        flash(f"Só há {p['estoque']} unidade(s) de '{p['nome']}' em estoque.", "erro")
    else:
        cart[str(pid)] = novo
        session["cart"] = cart
        flash(f"'{p['nome']}' adicionado ao carrinho.", "ok")
    return redirect(request.referrer or url_for("vitrine"))


@app.route("/carrinho", methods=["GET", "POST"])
def carrinho():
    db = get_db()
    cart = session.get("cart", {})
    if request.method == "POST":
        acao = request.form.get("acao")
        if acao == "remover":
            cart.pop(request.form.get("pid", ""), None)
            session["cart"] = cart
            return redirect(url_for("carrinho"))
        if acao == "finalizar":
            itens = [(int(k), v) for k, v in cart.items()]
            try:
                if not request.form.get("nome", "").strip():
                    raise ValueError("Informe seu nome.")
                vid, codigo = criar_venda(
                    itens, "virtual",
                    cliente_nome=request.form.get("nome", ""),
                    cliente_tel=request.form.get("tel", ""),
                    forma_pgto=request.form.get("pgto", "Combinar na entrega/retirada"),
                    entrega=request.form.get("entrega") == "1",
                    endereco=request.form.get("endereco", ""),
                    taxa=to_float(os.environ.get("TAXA_ENTREGA", "8.00")),
                )
            except ValueError as e:
                flash(str(e), "erro")
                return redirect(url_for("carrinho"))
            session.pop("cart", None)
            return redirect(url_for("acompanhar", codigo=codigo, novo=1))
    linhas, total = [], 0.0
    for k, qtd in cart.items():
        p = db.execute("SELECT * FROM pecas WHERE id=?", (int(k),)).fetchone()
        if p:
            linhas.append((p, qtd, p["preco"] * qtd))
            total += p["preco"] * qtd
    taxa = to_float(os.environ.get("TAXA_ENTREGA", "8.00"))
    return render_template("carrinho.html", linhas=linhas, total=total, taxa=taxa)


@app.route("/acompanhar", methods=["GET", "POST"])
@app.route("/acompanhar/<codigo>")
def acompanhar(codigo=None):
    if request.method == "POST":
        return redirect(url_for("acompanhar", codigo=request.form.get("codigo", "").strip().upper()))
    venda, itens = None, []
    codigo = codigo or request.args.get("codigo", "").strip() or None
    if codigo:
        db = get_db()
        venda = db.execute("SELECT * FROM vendas WHERE codigo_acompanhamento=?", (codigo.upper(),)).fetchone()
        if venda:
            itens = db.execute("""SELECT p.nome, i.quantidade, i.preco_unit FROM itens_venda i
                                  JOIN pecas p ON p.id=i.peca_id WHERE i.venda_id=?""", (venda["id"],)).fetchall()
        else:
            flash("Pedido não encontrado. Confira o código.", "erro")
    return render_template("acompanhar.html", venda=venda, itens=itens, codigo=codigo)


@app.route("/feedback", methods=["GET", "POST"])
def feedback():
    if request.method == "POST":
        nome = request.form.get("nome", "").strip()
        nota = to_int(request.form.get("nota"), 0)
        if not nome or not 1 <= nota <= 5:
            flash("Informe seu nome e uma nota de 1 a 5.", "erro")
        else:
            get_db().execute(
                "INSERT INTO feedbacks (data, nome, perfil, nota, comentario) VALUES (?,?,?,?,?)",
                (agora(), nome, request.form.get("perfil", ""), nota, request.form.get("comentario", "").strip()))
            get_db().commit()
            flash("Obrigado pelo seu feedback!", "ok")
            return redirect(url_for("feedback"))
    return render_template("feedback.html")


# ---------------------------------------------------------------- login
@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        usuario = request.form.get("usuario", "").strip()
        c = get_db().execute("SELECT * FROM colaboradores WHERE usuario=? AND ativo=1", (usuario,)).fetchone()
        if c and check_password_hash(c["senha_hash"], request.form.get("senha", "")):
            session.clear()
            session.update(uid=c["id"], nome=c["nome"], perfil=c["perfil"], usuario=c["usuario"])
            log_acesso(c["usuario"], "login")
            get_db().commit()
            nxt = request.args.get("next", "")
            return redirect(nxt if nxt.startswith("/") and not nxt.startswith("//") else url_for("painel"))
        log_acesso(usuario or "(vazio)", "login_falhou")
        get_db().commit()
        flash("Usuário ou senha inválidos.", "erro")
    return render_template("login.html")


@app.route("/sair")
def sair():
    if "uid" in session:
        log_acesso(session.get("usuario", ""), "logout")
        get_db().commit()
    session.clear()
    return redirect(url_for("vitrine"))


# ---------------------------------------------------------------- painel
@app.route("/painel")
@login_required()
def painel():
    db = get_db()
    hoje = datetime.now().strftime("%Y-%m-%d")
    resumo = db.execute(
        "SELECT COUNT(*) n, COALESCE(SUM(total),0) t FROM vendas WHERE status<>'cancelado' AND date(data)=?", (hoje,)).fetchone()
    pendentes = db.execute("SELECT COUNT(*) FROM vendas WHERE status IN ('pendente','em_preparo','saiu')").fetchone()[0]
    baixo = db.execute("SELECT * FROM pecas WHERE ativo=1 AND estoque<=estoque_min ORDER BY estoque").fetchall()
    return render_template("painel.html", resumo=resumo, pendentes=pendentes, baixo=baixo)


# ---------------------------------------------------------------- peças
@app.route("/pecas")
@login_required()
def pecas():
    q = request.args.get("q", "").strip()
    sql = "SELECT * FROM pecas WHERE ativo=1"
    args = []
    if q:
        sql += " AND (nome LIKE ? OR codigo LIKE ?)"
        args = [f"%{q}%"] * 2
    return render_template("pecas.html", pecas=get_db().execute(sql + " ORDER BY nome", args).fetchall(), q=q)


@app.route("/pecas/nova", methods=["GET", "POST"])
@app.route("/pecas/<int:pid>/editar", methods=["GET", "POST"])
@login_required(admin=True)
def peca_form(pid=None):
    db = get_db()
    peca = db.execute("SELECT * FROM pecas WHERE id=? AND ativo=1", (pid,)).fetchone() if pid else None
    if pid and not peca:
        abort(404)
    if request.method == "POST":
        f = request.form
        dados = (f.get("codigo", "").strip(), f.get("nome", "").strip(), f.get("descricao", "").strip(),
                 f.get("categoria", "").strip(), to_float(f.get("preco")), to_int(f.get("estoque_min")),
                 1 if f.get("publicado") else 0)
        if not dados[0] or not dados[1] or dados[4] < 0:
            flash("Código, nome e um preço válido são obrigatórios.", "erro")
            return render_template("peca_form.html", peca=f)
        try:
            if peca:
                db.execute("""UPDATE pecas SET codigo=?, nome=?, descricao=?, categoria=?, preco=?,
                              estoque_min=?, publicado=? WHERE id=?""", dados + (pid,))
                log_historico("Peça editada", f"{dados[0]} - {dados[1]}")
            else:
                est = max(0, to_int(f.get("estoque")))
                cur = db.execute("""INSERT INTO pecas (codigo,nome,descricao,categoria,preco,estoque_min,publicado,estoque)
                                    VALUES (?,?,?,?,?,?,?,?)""", dados + (est,))
                if est:
                    db.execute("INSERT INTO movimentos (peca_id,tipo,quantidade,motivo,colaborador,data) VALUES (?,?,?,?,?,?)",
                               (cur.lastrowid, "entrada", est, "Estoque inicial", session["nome"], agora()))
                log_historico("Peça cadastrada", f"{dados[0]} - {dados[1]}")
            db.commit()
        except sqlite3.IntegrityError:
            db.rollback()
            flash("Já existe uma peça com esse código.", "erro")
            return render_template("peca_form.html", peca=f)
        flash("Peça salva.", "ok")
        return redirect(url_for("pecas"))
    return render_template("peca_form.html", peca=peca)


@app.post("/pecas/<int:pid>/excluir")
@login_required(admin=True)
def peca_excluir(pid):
    db = get_db()
    p = db.execute("SELECT * FROM pecas WHERE id=? AND ativo=1", (pid,)).fetchone()
    if p:
        db.execute("UPDATE pecas SET ativo=0, publicado=0 WHERE id=?", (pid,))  # exclusão lógica: preserva histórico
        log_historico("Peça removida", f"{p['codigo']} - {p['nome']}")
        db.commit()
        flash("Peça removida (o histórico de vendas é preservado).", "ok")
    return redirect(url_for("pecas"))


# ---------------------------------------------------------------- estoque
@app.route("/estoque", methods=["GET", "POST"])
@login_required()
def estoque():
    db = get_db()
    if request.method == "POST":
        pid, qtd = to_int(request.form.get("peca_id")), to_int(request.form.get("quantidade"))
        tipo = request.form.get("tipo")
        p = db.execute("SELECT * FROM pecas WHERE id=? AND ativo=1", (pid,)).fetchone()
        if not p or qtd <= 0 or tipo not in ("entrada", "saida", "ajuste"):
            flash("Dados inválidos.", "erro")
        else:
            if tipo == "entrada":
                novo = p["estoque"] + qtd
            elif tipo == "saida":
                novo = p["estoque"] - qtd
            else:  # ajuste: define o saldo
                novo = qtd
            if novo < 0:
                flash("A saída excede o estoque disponível.", "erro")
            else:
                db.execute("UPDATE pecas SET estoque=? WHERE id=?", (novo, pid))
                db.execute("INSERT INTO movimentos (peca_id,tipo,quantidade,motivo,colaborador,data) VALUES (?,?,?,?,?,?)",
                           (pid, tipo, qtd, request.form.get("motivo", "").strip(), session["nome"], agora()))
                log_historico("Movimento de estoque", f"{tipo} de {qtd} - {p['nome']} (saldo: {novo})")
                db.commit()
                flash("Movimento registrado.", "ok")
        return redirect(url_for("estoque"))
    pecas_ = db.execute("SELECT * FROM pecas WHERE ativo=1 ORDER BY nome").fetchall()
    movs = db.execute("""SELECT m.*, p.nome, p.codigo FROM movimentos m JOIN pecas p ON p.id=m.peca_id
                         ORDER BY m.id DESC LIMIT 100""").fetchall()
    return render_template("estoque.html", pecas=pecas_, movs=movs)


# ---------------------------------------------------------------- colaboradores
@app.route("/colaboradores")
@login_required(admin=True)
def colaboradores():
    return render_template("colaboradores.html",
                           lista=get_db().execute("SELECT * FROM colaboradores ORDER BY nome").fetchall())


@app.route("/colaboradores/novo", methods=["GET", "POST"])
@app.route("/colaboradores/<int:cid>/editar", methods=["GET", "POST"])
@login_required(admin=True)
def colaborador_form(cid=None):
    db = get_db()
    c = db.execute("SELECT * FROM colaboradores WHERE id=?", (cid,)).fetchone() if cid else None
    if cid and not c:
        abort(404)
    if request.method == "POST":
        f = request.form
        nome, usuario = f.get("nome", "").strip(), f.get("usuario", "").strip()
        perfil = f.get("perfil") if f.get("perfil") in ("admin", "vendedor") else "vendedor"
        senha = f.get("senha", "")
        ativo = 1 if f.get("ativo") else 0
        if not nome or not usuario or (not c and len(senha) < 6) or (senha and len(senha) < 6):
            flash("Nome, usuário e senha (mínimo 6 caracteres) são obrigatórios.", "erro")
            return render_template("colaborador_form.html", c=f)
        if c and c["id"] == session["uid"] and (not ativo or perfil != "admin"):
            flash("Você não pode desativar nem rebaixar o seu próprio acesso.", "erro")
            return render_template("colaborador_form.html", c=f)
        try:
            if c:
                db.execute("UPDATE colaboradores SET nome=?, usuario=?, perfil=?, ativo=? WHERE id=?",
                           (nome, usuario, perfil, ativo, cid))
                if senha:
                    db.execute("UPDATE colaboradores SET senha_hash=? WHERE id=?", (generate_password_hash(senha), cid))
                log_historico("Colaborador editado", usuario)
            else:
                db.execute("INSERT INTO colaboradores (nome,usuario,senha_hash,perfil,ativo) VALUES (?,?,?,?,?)",
                           (nome, usuario, generate_password_hash(senha), perfil, ativo))
                log_historico("Colaborador cadastrado", usuario)
            db.commit()
        except sqlite3.IntegrityError:
            db.rollback()
            flash("Este usuário já existe.", "erro")
            return render_template("colaborador_form.html", c=f)
        flash("Colaborador salvo.", "ok")
        return redirect(url_for("colaboradores"))
    return render_template("colaborador_form.html", c=c)


# ---------------------------------------------------------------- vendas (balcão)
@app.route("/vendas")
@login_required()
def vendas():
    rows = get_db().execute("""SELECT v.*, c.nome AS vendedor FROM vendas v
                               LEFT JOIN colaboradores c ON c.id=v.colaborador_id
                               ORDER BY v.id DESC LIMIT 200""").fetchall()
    return render_template("vendas.html", vendas=rows)


@app.route("/vendas/nova", methods=["GET", "POST"])
@login_required()
def venda_nova():
    db = get_db()
    pecas_ = db.execute("SELECT * FROM pecas WHERE ativo=1 AND estoque>0 ORDER BY nome").fetchall()
    if request.method == "POST":
        f = request.form
        itens = []
        for pid, qtd in zip(f.getlist("peca_id"), f.getlist("quantidade")):
            if pid and to_int(qtd) > 0:
                itens.append((to_int(pid), to_int(qtd)))
        try:
            vid, _ = criar_venda(
                itens, "loja", colaborador_id=session["uid"],
                cliente_nome=f.get("cliente_nome", ""), cliente_tel=f.get("cliente_tel", ""),
                forma_pgto=f.get("forma_pgto", ""), entrega=f.get("entrega") == "1",
                endereco=f.get("endereco", ""), taxa=to_float(f.get("taxa")))
            flash(f"Venda #{vid} registrada.", "ok")
            return redirect(url_for("venda_detalhe", vid=vid))
        except ValueError as e:
            flash(str(e), "erro")
    return render_template("venda_nova.html", pecas=pecas_)


@app.route("/vendas/<int:vid>")
@login_required()
def venda_detalhe(vid):
    db = get_db()
    v = db.execute("""SELECT v.*, c.nome AS vendedor FROM vendas v
                      LEFT JOIN colaboradores c ON c.id=v.colaborador_id WHERE v.id=?""", (vid,)).fetchone()
    if not v:
        abort(404)
    itens = db.execute("""SELECT p.nome, p.codigo, i.quantidade, i.preco_unit FROM itens_venda i
                          JOIN pecas p ON p.id=i.peca_id WHERE i.venda_id=?""", (vid,)).fetchall()
    return render_template("venda_detalhe.html", v=v, itens=itens)


@app.post("/vendas/<int:vid>/status")
@login_required()
def venda_status(vid):
    novo = request.form.get("status")
    db = get_db()
    v = db.execute("SELECT * FROM vendas WHERE id=?", (vid,)).fetchone()
    if not v or novo not in STATUS_ENTREGA:
        abort(400)
    if v["status"] == "cancelado":
        flash("Venda cancelada não pode ser alterada.", "erro")
    elif novo == "cancelado":
        try:
            cancelar_venda(vid)
            flash("Venda cancelada e estoque devolvido.", "ok")
        except ValueError as e:
            flash(str(e), "erro")
    else:
        db.execute("UPDATE vendas SET status=? WHERE id=?", (novo, vid))
        log_historico("Status do pedido", f"Venda #{vid}: {STATUS_ENTREGA[novo]}")
        db.commit()
        flash("Status atualizado.", "ok")
    return redirect(url_for("venda_detalhe", vid=vid))


@app.route("/entregas")
@login_required()
def entregas():
    rows = get_db().execute("""SELECT * FROM vendas WHERE entrega=1 AND status NOT IN ('entregue','cancelado')
                               ORDER BY data""").fetchall()
    retiradas = get_db().execute("""SELECT * FROM vendas WHERE entrega=0 AND canal='virtual'
                                    AND status NOT IN ('entregue','cancelado') ORDER BY data""").fetchall()
    return render_template("entregas.html", entregas=rows, retiradas=retiradas)


# ---------------------------------------------------------------- relatórios / histórico / acessos
def periodo():
    hoje = datetime.now().strftime("%Y-%m-%d")
    de = request.args.get("de") or datetime.now().strftime("%Y-%m-01")
    ate = request.args.get("ate") or hoje
    return de, ate


@app.route("/relatorios")
@login_required()
def relatorios():
    db = get_db()
    de, ate = periodo()
    base = "FROM vendas v WHERE v.status<>'cancelado' AND date(v.data) BETWEEN ? AND ?"
    resumo = db.execute(f"SELECT COUNT(*) n, COALESCE(SUM(total),0) t {base}", (de, ate)).fetchone()
    por_canal = db.execute(f"SELECT canal, COUNT(*) n, COALESCE(SUM(total),0) t {base} GROUP BY canal", (de, ate)).fetchall()
    top = db.execute("""SELECT p.codigo, p.nome, SUM(i.quantidade) qtd, SUM(i.quantidade*i.preco_unit) t
                        FROM itens_venda i JOIN vendas v ON v.id=i.venda_id JOIN pecas p ON p.id=i.peca_id
                        WHERE v.status<>'cancelado' AND date(v.data) BETWEEN ? AND ?
                        GROUP BY p.id ORDER BY qtd DESC LIMIT 10""", (de, ate)).fetchall()
    por_vendedor = db.execute("""SELECT COALESCE(c.nome,'Vitrine virtual') nome, COUNT(*) n, SUM(v.total) t
                                 FROM vendas v LEFT JOIN colaboradores c ON c.id=v.colaborador_id
                                 WHERE v.status<>'cancelado' AND date(v.data) BETWEEN ? AND ?
                                 GROUP BY c.id ORDER BY t DESC""", (de, ate)).fetchall()
    baixo = db.execute("SELECT * FROM pecas WHERE ativo=1 AND estoque<=estoque_min ORDER BY estoque").fetchall()
    inventario = db.execute("SELECT COALESCE(SUM(estoque*preco),0) FROM pecas WHERE ativo=1").fetchone()[0]
    return render_template("relatorios.html", de=de, ate=ate, resumo=resumo, por_canal=por_canal,
                           top=top, por_vendedor=por_vendedor, baixo=baixo, inventario=inventario)


@app.route("/relatorios/vendas.csv")
@login_required()
def relatorio_csv():
    de, ate = periodo()
    rows = get_db().execute("""SELECT v.id, v.data, v.canal, COALESCE(c.nome,'') vendedor, v.cliente_nome,
                               v.forma_pgto, v.entrega, v.status, v.total
                               FROM vendas v LEFT JOIN colaboradores c ON c.id=v.colaborador_id
                               WHERE date(v.data) BETWEEN ? AND ? ORDER BY v.id""", (de, ate)).fetchall()
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";")
    w.writerow(["venda", "data", "canal", "vendedor", "cliente", "pagamento", "entrega", "status", "total"])
    for r in rows:
        w.writerow(list(r))
    return Response("﻿" + buf.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": f"attachment; filename=vendas_{de}_{ate}.csv"})


@app.route("/historico")
@login_required()
def historico():
    rows = get_db().execute("SELECT * FROM historico ORDER BY id DESC LIMIT 300").fetchall()
    return render_template("historico.html", rows=rows)


@app.route("/acessos")
@login_required(admin=True)
def acessos():
    rows = get_db().execute("SELECT * FROM acessos ORDER BY id DESC LIMIT 300").fetchall()
    fb = get_db().execute("SELECT * FROM feedbacks ORDER BY id DESC").fetchall()
    media = get_db().execute("SELECT AVG(nota) FROM feedbacks").fetchone()[0]
    return render_template("acessos.html", rows=rows, fb=fb, media=media)


init_db()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)), debug=False)
