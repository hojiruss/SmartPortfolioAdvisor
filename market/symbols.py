USDT_IRT = 'USDT_IRT'
GOLD_GRAM_IRT = 'GOLD_GRAM_IRT'
GOLD_OUNCE_USD = 'GOLD_OUNCE_USD'
YAGHOUT_IRT = 'YAGHOUT_IRT'
AYAR_IRT = 'AYAR_IRT'
ARAM_IRT = 'ARAM_IRT'

ALL_SYMBOLS = (USDT_IRT, GOLD_GRAM_IRT, GOLD_OUNCE_USD)

PRICE_GROUPS = {
    'usdt': (USDT_IRT,),
    'gold_gram': (GOLD_GRAM_IRT,),
    'gold_ounce': (GOLD_OUNCE_USD,),
    'funds': (YAGHOUT_IRT, AYAR_IRT, ARAM_IRT),# هر موقع صندق ها اضافه شدن به all symbols اضافه کنم -- یادآوری
}