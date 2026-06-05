import logging

def setup_logger(log_file="bot.log"):
    logger = logging.getLogger()
    logger.setLevel(logging.INFO)  # DEBUG para pegar todos os logs, mude para INFO em produção

    formatter = logging.Formatter('%(asctime)s - %(levelname)s - %(message)s')

    # Log no arquivo
    file_handler = logging.FileHandler(log_file)
    file_handler.setFormatter(formatter)
    logger.addHandler(file_handler)

    # Log no console
    console_handler = logging.StreamHandler()
    console_handler.setFormatter(formatter)
    logger.addHandler(console_handler)

    return logger