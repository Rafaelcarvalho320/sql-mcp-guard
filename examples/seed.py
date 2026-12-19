"""Create demo.db. Every person here is invented."""

from __future__ import annotations

import sqlite3
import sys

SCHEMA = """
CREATE TABLE clientes (
    id INTEGER PRIMARY KEY, nome TEXT, uf TEXT, cpf TEXT,
    senha_hash TEXT, observacao TEXT
);
CREATE TABLE pedidos (
    id INTEGER PRIMARY KEY, cliente_id INTEGER, centavos INTEGER, criado_em TEXT
);
CREATE TABLE salarios (id INTEGER PRIMARY KEY, nome TEXT, centavos INTEGER);
INSERT INTO clientes VALUES
    (1, 'Ana Exemplo', 'PA', '529.982.247-25', 'x1', 'Ligar em (91) 98765-4321'),
    (2, 'Bruno Exemplo', 'SP', '111.444.777-35', 'x2', 'CPF do pai: 529.982.247-25'),
    (3, 'Carla Exemplo', 'PA', '123.456.789-09', 'x3', NULL);
INSERT INTO pedidos VALUES
    (1, 1, 15000, '2026-11-02'), (2, 1, 5000, '2026-11-20'),
    (3, 2, 9900, '2026-12-01'), (4, 3, 100, '2026-12-05');
INSERT INTO salarios VALUES (1, 'Diretor Exemplo', 9999999);
"""


def create(path: str) -> None:
    connection = sqlite3.connect(path)
    connection.executescript(SCHEMA)
    connection.close()


if __name__ == "__main__":
    create(sys.argv[1] if len(sys.argv) > 1 else "demo.db")
