"""Carrega peças de EXEMPLO para testar/gravar o vídeo de demonstração.

Atenção: são dados fictícios. Não use esses dados como evidência de aplicação real
na comunidade - as evidências devem vir do uso pelos comerciantes de verdade.
Uso: python seed_demo.py
"""
import app as vendas

PECAS = [
    ("P001", "Pastilha de freio dianteira", "Freios", 89.90, 12, 4, "Jogo com 4 peças, linha popular."),
    ("P002", "Filtro de óleo", "Filtros", 32.50, 25, 8, "Compatível com diversos modelos."),
    ("P003", "Vela de ignição", "Motor", 24.00, 40, 10, "Unidade."),
    ("P004", "Correia dentada", "Motor", 119.00, 6, 3, "Verifique o modelo do veículo."),
    ("P005", "Lâmpada H4 12V", "Elétrica", 18.00, 30, 10, "Par de lâmpadas."),
    ("P006", "Amortecedor traseiro", "Suspensão", 210.00, 3, 2, "Unidade."),
]

with vendas.app.app_context():
    db = vendas.get_db()
    for cod, nome, cat, preco, est, minimo, desc in PECAS:
        if db.execute("SELECT 1 FROM pecas WHERE codigo=?", (cod,)).fetchone():
            continue
        cur = db.execute("""INSERT INTO pecas (codigo,nome,categoria,preco,estoque,estoque_min,descricao,publicado)
                            VALUES (?,?,?,?,?,?,?,1)""", (cod, nome, cat, preco, est, minimo, desc))
        db.execute("INSERT INTO movimentos (peca_id,tipo,quantidade,motivo,colaborador,data) VALUES (?,?,?,?,?,?)",
                   (cur.lastrowid, "entrada", est, "Estoque inicial (demo)", "Sistema", vendas.agora()))
    db.commit()
print("Peças de demonstração carregadas.")
