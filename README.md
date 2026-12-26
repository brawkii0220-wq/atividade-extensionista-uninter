# Sistema de Vendas para Lojas Físicas com Vitrine Virtual

Atividade Extensionista – UNINTER · CST em Análise e Desenvolvimento de Sistemas
Autor: Bruno Henrique Nonato Gonçalves (RU 4919651)
ODS 9 – Indústria, inovação e infraestrutura · Aplicação: pequenos comércios de Mariana – MG

Sistema web que ajuda lojas pequenas a organizar o negócio e a vender também de forma virtual,
**sem depender de redes sociais**: cada loja tem sua própria vitrine online, com pedidos,
retirada na loja ou entrega a domicílio.

## Funcionalidades (objetivos da proposta)

| Objetivo | Onde está |
|---|---|
| Banco de dados para organização | SQLite (`vendas.db`), criado automaticamente |
| Cadastro de peças | menu **Peças** |
| Cadastro de colaboradores | menu **Colaboradores** (admin) – perfis administrador/vendedor |
| Controle de inventário | menu **Estoque** (entrada, saída, ajuste) + alerta de estoque mínimo |
| Gestão de vendas | **Nova venda** (balcão) e pedidos da vitrine; cancelamento devolve o estoque |
| Histórico | menu **Histórico** (quem fez o quê e quando) |
| Relatórios | menu **Relatórios** (faturamento, ticket médio, mais vendidas, por vendedor, reposição, CSV) |
| Entrega a domicílio | opção no carrinho/venda; menu **Entregas** controla a situação do pedido |
| Vitrine virtual | página inicial pública; o cliente acompanha o pedido por um código |
| Evidências da atividade | **Acessos e feedbacks** (usuário, data e horário) e página pública **Dar feedback** |

Acessibilidade (Desenho Universal): fonte grande, alto contraste (inclui modo escuro), foco visível,
navegação por teclado, rótulos em todos os campos e mensagens claras de erro.

## Como executar

```bash
pip install -r requirements.txt
python app.py          # abre em http://localhost:5000
```

- Primeiro acesso: usuário `admin`, senha `admin123` — **troque em Colaboradores > Editar**,
  ou defina antes `ADMIN_PASSWORD=sua_senha` ao iniciar.
- Variáveis opcionais: `PORT`, `SECRET_KEY`, `TAXA_ENTREGA` (padrão 8.00), `VENDAS_DB` (caminho do banco).
- Dados de exemplo para demonstração: `python seed_demo.py`
- Testes automatizados: `python -m unittest -v`

## Estrutura

```
app.py            rotas, regras de negócio e banco (SQLite)
templates/        páginas HTML (Jinja2)
static/style.css  estilos
test_app.py       testes dos fluxos principais
seed_demo.py      peças fictícias para demonstração
```

## Observações

- Exclusão de peça é lógica (a peça some da loja, mas o histórico de vendas é preservado).
- Venda e baixa de estoque ocorrem em uma única transação (não vende além do estoque).
- Para uso real na internet, publique atrás de HTTPS e defina `SECRET_KEY` e `ADMIN_PASSWORD`.
