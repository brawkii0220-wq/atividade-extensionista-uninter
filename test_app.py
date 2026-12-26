"""Testes dos fluxos principais. Execute: python -m unittest -v"""
import os
import tempfile
import unittest

_tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
_tmp.close()
os.environ["VENDAS_DB"] = _tmp.name
os.environ["ADMIN_PASSWORD"] = "admin123"

import app as vendas  # noqa: E402


class Fluxos(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        vendas.app.config["TESTING"] = True
        cls.c = vendas.app.test_client()

    def login(self, client, user="admin", pw="admin123"):
        return client.post("/login", data={"usuario": user, "senha": pw}, follow_redirects=True)

    def estoque(self, codigo):
        with vendas.app.app_context():
            return vendas.get_db().execute("SELECT estoque FROM pecas WHERE codigo=?", (codigo,)).fetchone()[0]

    def test_01_login_invalido_e_valido(self):
        r = self.c.post("/login", data={"usuario": "admin", "senha": "errada"})
        self.assertIn("inválidos".encode(), r.data)
        r = self.login(self.c)
        self.assertIn("Olá, Administrador".encode(), r.data)

    def test_02_cadastro_peca_e_colaborador(self):
        self.login(self.c)
        r = self.c.post("/pecas/nova", data={"codigo": "P001", "nome": "Pastilha de freio", "categoria": "Freios",
                                              "preco": "89,90", "estoque": "10", "estoque_min": "3", "publicado": "1"},
                        follow_redirects=True)
        self.assertIn("Peça salva".encode(), r.data)
        dup = self.c.post("/pecas/nova", data={"codigo": "P001", "nome": "X", "preco": "1"})
        self.assertIn("Já existe".encode(), dup.data)
        r = self.c.post("/colaboradores/novo", data={"nome": "Maria", "usuario": "maria", "senha": "senha123",
                                                       "perfil": "vendedor", "ativo": "1"}, follow_redirects=True)
        self.assertIn("Colaborador salvo".encode(), r.data)

    def test_03_venda_balcao_baixa_estoque(self):
        self.login(self.c)
        antes = self.estoque("P001")
        with vendas.app.app_context():
            pid = vendas.get_db().execute("SELECT id FROM pecas WHERE codigo='P001'").fetchone()[0]
        r = self.c.post("/vendas/nova", data={"peca_id": [str(pid)], "quantidade": ["2"], "forma_pgto": "Pix"},
                        follow_redirects=True)
        self.assertIn("registrada".encode(), r.data)
        self.assertEqual(self.estoque("P001"), antes - 2)

    def test_04_estoque_insuficiente_nao_vende(self):
        self.login(self.c)
        with vendas.app.app_context():
            pid = vendas.get_db().execute("SELECT id FROM pecas WHERE codigo='P001'").fetchone()[0]
        antes = self.estoque("P001")
        r = self.c.post("/vendas/nova", data={"peca_id": [str(pid)], "quantidade": ["9999"]}, follow_redirects=True)
        self.assertIn("Estoque insuficiente".encode(), r.data)
        self.assertEqual(self.estoque("P001"), antes)

    def test_05_pedido_virtual_com_entrega_e_cancelamento(self):
        cli = vendas.app.test_client()
        with vendas.app.app_context():
            pid = vendas.get_db().execute("SELECT id FROM pecas WHERE codigo='P001'").fetchone()[0]
        antes = self.estoque("P001")
        cli.post(f"/carrinho/add/{pid}", data={"qtd": "1"})
        # entrega sem endereço deve falhar
        r = cli.post("/carrinho", data={"acao": "finalizar", "nome": "Cliente", "entrega": "1", "endereco": ""},
                     follow_redirects=True)
        self.assertIn("endereço".encode(), r.data)
        self.assertEqual(self.estoque("P001"), antes)
        r = cli.post("/carrinho", data={"acao": "finalizar", "nome": "Cliente", "entrega": "1",
                                         "endereco": "Rua A, 10"}, follow_redirects=True)
        self.assertIn("Pedido realizado".encode(), r.data)
        self.assertEqual(self.estoque("P001"), antes - 1)
        with vendas.app.app_context():
            v = vendas.get_db().execute("SELECT * FROM vendas ORDER BY id DESC LIMIT 1").fetchone()
            self.assertEqual(v["canal"], "virtual")
            self.assertAlmostEqual(v["total"], 89.90 + 8.00, places=2)  # taxa definida no servidor
            vid = v["id"]
        self.login(self.c)
        self.c.post(f"/vendas/{vid}/status", data={"status": "cancelado"})
        self.assertEqual(self.estoque("P001"), antes)  # estoque devolvido
        self.c.post(f"/vendas/{vid}/status", data={"status": "cancelado"})
        self.assertEqual(self.estoque("P001"), antes)  # cancelar duas vezes não duplica

    def test_06_vendedor_nao_acessa_area_admin(self):
        v = vendas.app.test_client()
        self.login(v, "maria", "senha123")
        r = v.get("/colaboradores", follow_redirects=True)
        self.assertIn("restrita".encode(), r.data)
        self.assertEqual(v.get("/pecas/nova").status_code, 302)

    def test_07_sem_login_redireciona(self):
        self.assertEqual(vendas.app.test_client().get("/painel").status_code, 302)

    def test_08_relatorio_historico_acessos_feedback(self):
        cli = vendas.app.test_client()
        r = cli.post("/feedback", data={"nome": "João", "nota": "5", "comentario": "Fácil de usar"}, follow_redirects=True)
        self.assertIn("Obrigado".encode(), r.data)
        self.login(self.c)
        self.assertEqual(self.c.get("/relatorios").status_code, 200)
        csv = self.c.get("/relatorios/vendas.csv")
        self.assertEqual(csv.status_code, 200)
        self.assertIn(b"venda;data;canal", csv.data)
        self.assertIn("Venda registrada".encode(), self.c.get("/historico").data)
        ac = self.c.get("/acessos").data.decode()
        self.assertIn("Entrou", ac)
        self.assertIn("Tentativa de login recusada", ac)
        self.assertIn("Fácil de usar", ac)

    def test_09_paginas_publicas(self):
        cli = vendas.app.test_client()
        for url in ("/", "/carrinho", "/acompanhar", "/feedback", "/login"):
            self.assertEqual(cli.get(url).status_code, 200, url)
        self.assertEqual(cli.get("/acompanhar/NAOEXISTE").status_code, 200)

    def test_10_admin_nao_se_desativa(self):
        self.login(self.c)
        r = self.c.post("/colaboradores/1/editar", data={"nome": "Administrador", "usuario": "admin",
                                                          "perfil": "vendedor", "ativo": "1"})
        self.assertIn("próprio acesso".encode(), r.data)


if __name__ == "__main__":
    unittest.main()
