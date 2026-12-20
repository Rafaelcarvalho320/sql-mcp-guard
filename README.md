# sql-mcp-guard

[![ci](https://github.com/Rafaelcarvalho320/sql-mcp-guard/actions/workflows/ci.yml/badge.svg)](https://github.com/Rafaelcarvalho320/sql-mcp-guard/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

Um servidor [MCP](https://modelcontextprotocol.io) que deixa um agente de IA consultar um banco SQL **sem confiar no agente**: só leitura, só as tabelas liberadas, dados pessoais mascarados e tudo registrado.

*[English summary below](#english-summary).*

## O problema

Dar um banco para um agente costuma ser uma linha de configuração com a senha do banco dentro. A partir daí, quem decide o que é executado é um modelo que pode errar, ou que pode ser convencido por um texto malicioso gravado em uma das próprias linhas que ele lê.

Pedir no prompt para ele "só fazer SELECT" não é controle de acesso. E `SELECT` sozinho já é suficiente para vazar a tabela de salários.

## Como funciona

```
agente ──MCP──▶ guard ──▶ banco ──▶ máscara ──▶ agente
                  │         │          │
                  │         │          └─ CPF, CNPJ, cartão, telefone e e-mail viram [cpf], [phone]…
                  │         └─ somente leitura, com limite de tempo, imposto pelo próprio banco
                  └─ analisa a árvore do SQL e regenera a consulta
```

A política é um arquivo TOML que uma pessoa revisa:

```toml
[limits]
max_rows = 50

[tables.clientes]
description = "Um registro por cliente"
hidden = ["cpf", "senha_hash"]
```

Tabela que não está na lista não existe para o agente. Coluna em `hidden` não pode ser usada **em lugar nenhum** da consulta, nem em filtro:

```console
$ sql-mcp-guard --policy examples/policy.toml --sqlite demo.db check "SELECT * FROM clientes"
SELECT "clientes"."id" AS "id", "clientes"."nome" AS "nome", "clientes"."uf" AS "uf", "clientes"."observacao" AS "observacao" FROM "clientes" AS "clientes"

$ sql-mcp-guard --policy examples/policy.toml --sqlite demo.db check "SELECT nome FROM clientes WHERE cpf LIKE '529%'"
refused: a column does not exist or is not available; call describe_table
```

## O que é recusado

| Tentativa | Por que passaria em um filtro ingênuo |
| --- | --- |
| `SELECT nome FROM clientes WHERE cpf LIKE '529%'` | a coluna não aparece no resultado, mas um sim/não por consulta basta para descobrir o valor |
| `... GROUP BY uf HAVING max(cpf) > '5'` | o mesmo, escondido no `HAVING` |
| `WITH d AS (DELETE ... RETURNING nome) SELECT nome FROM d` | começa com `WITH` e termina com `SELECT` |
| `... (WITH salarios AS (...) SELECT ...)` com `salarios` também do lado de fora | a CTE de dentro serve de álibi para a tabela real de fora |
| `SELECT c FROM clientes c` | no PostgreSQL isso devolve a linha inteira |
| `SELECT pg_read_file('/etc/passwd')` | é um `SELECT` |

Todos esses casos estão em [`tests/test_guard.py`](tests/test_guard.py), nos dois dialetos quando se aplicam.

## Duas camadas, de propósito

Um analisador de SQL tem bugs, então o banco recusa por conta própria:

- **SQLite:** arquivo aberto com `mode=ro` e um *authorizer* que confere cada coluna lida contra a mesma política. Há testes que pulam a primeira camada e verificam que a segunda recusa sozinha.
- **PostgreSQL:** transação `READ ONLY`, `statement_timeout` e cursor no servidor. As permissões por coluna pertencem ao usuário do banco, e o comando `grants` as escreve a partir da política:

```console
$ sql-mcp-guard --policy policy.toml grants agente
GRANT SELECT ("id", "nome", "uf", "observacao") ON public."clientes" TO "agente";
```

**No PostgreSQL, use um usuário próprio com esses `GRANT`s.** Sem eles, colunas ocultas dependem só da primeira camada.

## Rodando localmente

```bash
git clone https://github.com/Rafaelcarvalho320/sql-mcp-guard && cd sql-mcp-guard
pip install ".[dev]"            # ou ".[dev,postgres]"
python examples/seed.py demo.db # pessoas inventadas
pytest
```

Em um cliente MCP:

```json
{
  "mcpServers": {
    "banco": {
      "command": "sql-mcp-guard",
      "args": ["--policy", "/caminho/policy.toml", "--sqlite", "/caminho/demo.db",
               "serve", "--audit", "/caminho/audit.jsonl"]
    }
  }
}
```

Para PostgreSQL, tire o `--sqlite` e defina `SQL_MCP_GUARD_DSN` no ambiente. A senha não é aceita como argumento, porque argumentos são visíveis para qualquer processo da máquina.

## Decisões que moldaram o código

- **`HAVING` furava a validação.** O `qualify` do sqlglot recusa colunas desconhecidas, menos dentro de `HAVING`. Um teste de ataque mostrou isso, e hoje cada coluna é resolvida de novo, no próprio escopo.
- **O SQL executado nunca é o texto recebido.** Ele é regenerado a partir da árvore verificada, para o banco não ler algo diferente do que o analisador leu.
- **Funções são uma lista de permitidas.** Uma lista de proibidas estaria desatualizada na próxima versão do banco.
- **A recusa não confirma nada.** Coluna oculta e coluna inexistente recebem a mesma mensagem.
- **O log não guarda valores.** `WHERE nome = 'Ana'` é registrado como `WHERE nome = ?`. SQL que não pode ser analisado não é registrado, porque não dá para limpá-lo.
- **CPF em coluna inteira ou NUMERIC perde o zero à esquerda**, comum em bancos legados. Números são completados com zeros antes da verificação do dígito.
- **Erro de digitação na política é erro.** `hiden = ["cpf"]` derruba o servidor em vez de expor a coluna em silêncio.

## Limitações

- A máscara reconhece formatos, não significado: **nomes e endereços não são mascarados**. Para esses, use `hidden`.
- **CNPJ com letras**, emitido desde julho de 2026, ainda não é reconhecido pela máscara. Use `hidden` nessa coluna.
- A máscara atua na célula. Uma consulta pode fatiar o texto com `substr` e escapar dela. Se a coluna tem dado pessoal, esconda a coluna.
- Agregações sobre poucas linhas ainda podem identificar alguém. Não há privacidade diferencial aqui.
- Consultas recursivas e tabelas fora do esquema `public` são recusadas.

## English summary

An MCP server that gives an AI agent read-only access to SQLite or PostgreSQL without trusting the agent. A reviewed TOML policy lists the visible tables and the hidden columns. Each query is parsed, every table and column is resolved in its own scope, and the SQL is regenerated from the checked tree. Hidden columns cannot be used even in filters, since a yes/no answer is enough to leak a value. The database enforces read-only access again on its own. Brazilian personal data in cells is masked, and the audit log stores queries without their literals.

## Licença

[MIT](LICENSE)
