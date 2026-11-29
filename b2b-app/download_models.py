from transformers import AutoTokenizer, AutoModelForSeq2SeqLM, AutoModel

print("1/2: Offline 4-dil tercume modeli yuklenir (NLLB-200-600M)...")
nllb = "facebook/nllb-200-distilled-600M"
AutoTokenizer.from_pretrained(nllb)
AutoModelForSeq2SeqLM.from_pretrained(nllb)

print("2/2: Offline cox-dilli AI axtaris modeli yuklenir...")
emb = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
AutoTokenizer.from_pretrained(emb)
AutoModel.from_pretrained(emb)

print("HAMISI LOKAL CACHE-E YAZILDI!")
