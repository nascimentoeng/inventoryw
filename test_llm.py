import json
import os
import time
from dotenv import load_dotenv
from openai import OpenAI

load_dotenv()

client = OpenAI(
    base_url=os.getenv("LITELLM_BASE_URL"),
    api_key=os.getenv("LITELLM_API_KEY"),
)

TEXTO_OCR_FAKE = """
ITEM NUMBER KC0O12345
B0X NUMBER WG123456
QUANTITY 12 PC
"""

SYSTEM = "Voce e um extrator de dados de etiquetas. Devolva apenas JSON valido, sem texto extra."

USER = f"""
Deste texto de OCR, extraia:
- item_number: codigo que comeca com KC, BD, PK, BP, BF + numeros
- box_number: codigo que comeca com WG, RJ, SZ + numeros
- quantity: numero apos QUANTITY ou antes de PC

Se nao achar, devolva null. Nao invente nada.

Texto:
{TEXTO_OCR_FAKE}
"""

for modelo in [
    "mistral/open-mistral-nemo",
    "cloudflare/@cf/meta/llama-3.3-70b-instruct-fp8-fast",
]:
    print(f"\n=== {modelo} ===")
    inicio = time.time()
    try:
        resp = client.chat.completions.create(
            model=modelo,
            messages=[
                {"role": "system", "content": SYSTEM},
                {"role": "user", "content": USER},
            ],
            temperature=0,
            max_tokens=300,
            response_format={"type": "json_object"},
        )
        fim = time.time()
        conteudo = resp.choices[0].message.content
        print(f"Tempo: {fim - inicio:.2f}s")
        print(f"Resposta bruta: {conteudo}")
        print(f"JSON parseado: {json.loads(conteudo)}")
    except Exception as e:
        print(f"ERRO: {e}")
