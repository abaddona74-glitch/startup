import requests
import json

OLLAMA_API_URL = "http://localhost:11434/api/generate"
# llama3.1:8b is good for 8GB VRAM. Alternatives: llama3.2:3b (lighter), qwen2.5:7b
MODEL_NAME = "llama3.1:8b"

def generate_response(context: str, query: str, model: str = MODEL_NAME, max_tokens: int = 2048) -> str:
    """
    Generates a response from the LLM based on the provided context and query.
    
    Args:
        context: The transcription or context text
        query: User's question about the context
        model: Ollama model name (default: llama3.1:8b)
        max_tokens: Maximum tokens in response (default: 2048)
    """
    prompt = f"""You are a helpful assistant. Use the following context to answer the user's question.
    
Context:
{context}

Question:
{query}

Answer:"""

    payload = {
        "model": model,
        "prompt": prompt,
        "stream": False,
        "options": {
            "num_predict": max_tokens,  # Max tokens to generate
            "num_ctx": 4096,            # Context window (fits in 8GB VRAM)
            "temperature": 0.7,
            "top_p": 0.9,
        }
    }

    try:
        response = requests.post(OLLAMA_API_URL, json=payload, timeout=120)
        response.raise_for_status()
        result = response.json()
        return result.get("response", "")
    except requests.exceptions.Timeout:
        return "Error: Request timed out. The model might be loading or processing a long request."
    except requests.exceptions.RequestException as e:
        print(f"Error communicating with Ollama: {e}")
        return f"Error: Could not connect to LLM. Ensure Ollama is running and model '{model}' is pulled. Run: ollama pull {model}"
    except Exception as e:
        print(f"Error generating response: {e}")
        return f"Error: {str(e)}"

def check_ollama_status() -> dict:
    """Check Ollama server status and list available models."""
    result = {"running": False, "models": []}
    try:
        response = requests.get("http://localhost:11434/", timeout=5)
        result["running"] = response.status_code == 200
        
        # Get list of available models
        if result["running"]:
            models_response = requests.get("http://localhost:11434/api/tags", timeout=5)
            if models_response.status_code == 200:
                models_data = models_response.json()
                result["models"] = [m.get("name") for m in models_data.get("models", [])]
    except:
        pass
    return result

def ensure_model_available(model: str = MODEL_NAME) -> bool:
    """Check if the specified model is available, suggest pulling if not."""
    status = check_ollama_status()
    if not status["running"]:
        print(f"[LLM] Ollama is not running. Start it with: ollama serve")
        return False
    
    if model not in status["models"] and not any(model in m for m in status["models"]):
        print(f"[LLM] Model '{model}' not found. Pull it with: ollama pull {model}")
        print(f"[LLM] Available models: {status['models']}")
        return False
    
    return True
