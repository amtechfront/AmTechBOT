import csv
import os
from datetime import datetime

import csv
import os

def log_trade(symbol, side, amount, price, result):
    with open("history.csv", "a", newline="") as f:
        writer = csv.writer(f)
        writer.writerow([symbol, side, amount, price, result])

def log_trade_history(symbol, side, quantity, price):
    filename = "trade_history.csv"
    file_exists = os.path.isfile(filename)

    with open(filename, mode="a", newline="", encoding="utf-8") as file:
        writer = csv.writer(file)
        if not file_exists:
            writer.writerow(["Timestamp", "Symbol", "Side", "Quantity", "Price", "Total"])
        timestamp = datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")
        total = round(quantity * price, 2)
        writer.writerow([timestamp, symbol, side, quantity, price, total])
def calcular_lucro_percentual(preco_atual, preco_compra):
    if preco_compra == 0:
        return 0
    return (preco_atual - preco_compra) / preco_compra
        
