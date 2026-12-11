from google import genai
c = genai.Client(api_key="AQ.Ab8RN6KtkSstImEd398_LFyl0-aj9eMnkW8q7ILj4qjqWUVBew")
for m in c.models.list():
    print(m.name)