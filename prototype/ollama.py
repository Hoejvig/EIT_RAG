"""Ollama's native chat, embeddings and typed decision APIs."""

import json
import math
import os
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


class ModelError(RuntimeError):
    pass


class StructuredOutputError(ModelError):
    pass


class Ollama:
    def __init__(self):
        self.base = os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")
        self.generator = os.environ.get("GENERATOR_MODEL", "qwen3.5:4b-q4_K_M")
        self.judge = os.environ.get("VERIFIER_MODEL", "laya:421m-english-bf16")
        self.embedding = os.environ.get("EMBEDDING_MODEL", "embeddinggemma-2:270m-q8_0-text")

    @property
    def models(self):
        return [self.generator, self.judge, self.embedding]

    def request(self, path, payload=None, timeout=180):
        request = Request(self.base + path, json.dumps(payload).encode() if payload is not None else None,
                          {"Content-Type": "application/json"})
        try:
            with urlopen(request, timeout=timeout) as response:
                return json.load(response)
        except HTTPError as error:
            raise ModelError(f"Ollama {path} returned HTTP {error.code}. Check model availability and Ollama version.") from error
        except TimeoutError as error:
            raise ModelError(f"Ollama {path} timed out after {timeout} seconds.") from error
        except (URLError, OSError, ValueError) as error:
            raise ModelError(f"Ollama {path} unavailable or returned an invalid response.") from error

    def missing(self):
        models = {item["name"] for item in self.request("/api/tags", timeout=3).get("models", [])}
        return [name for name in self.models if name not in models and f"{name}:latest" not in models]

    def embed(self, texts):
        response = self.request("/api/embed", {"model": self.embedding, "input": texts, "truncate": False})
        try:
            vectors = response["embeddings"]
            if len(vectors) != len(texts) or not vectors[0]:
                raise ValueError("Wrong embedding count")
            normalized = []
            for vector in vectors:
                magnitude = math.hypot(*vector)
                if not math.isfinite(magnitude) or not magnitude or len(vector) != len(vectors[0]):
                    raise ValueError("Invalid embedding vector")
                normalized.append([coordinate / magnitude for coordinate in vector])
            return normalized
        except (KeyError, IndexError, TypeError, ValueError) as error:
            raise ModelError("Ollama returned invalid embeddings.") from error

    def chat(self, system, state, schema, *, think=True, tokens=4096):
        response = self.request(
            "/api/chat",
            {"model": self.generator, "think": think, "stream": False, "format": schema,
             "options": {"temperature": 0, "num_ctx": 8192, "num_predict": tokens},
             "messages": [{"role": "system", "content": system},
                          {"role": "user", "content": json.dumps(state, ensure_ascii=False)}]},
        )
        try:
            value = json.loads(response["message"]["content"])
            if not isinstance(value, dict):
                raise ValueError("Expected an object")
        except (KeyError, TypeError, ValueError) as error:
            raise StructuredOutputError("Qwen did not return the required structured response.") from error
        metrics = {
            "model": self.generator,
            "thinking_requested": think,
            "thinking_returned": bool(response["message"].get("thinking")),
            "input_tokens": response.get("prompt_eval_count"),
            "output_tokens": response.get("eval_count"),
            "done_reason": response.get("done_reason"),
        }
        for field in ("load_duration", "prompt_eval_duration", "eval_duration", "total_duration"):
            duration = response.get(field)
            if isinstance(duration, (int, float)):
                metrics[field + "_ms"] = round(duration / 1_000_000)
        return value, metrics

    def decide(self, state, instructions, criteria):
        result = self.request(
            "/v1/systemone",
            {"model": self.judge, "state": state, "questions": {
                "evidence": {"type": "choice", "instructions": instructions, "criteria": criteria}
            }},
        )
        try:
            answer = result["answers"]["evidence"]
            confidence = answer["confidence"]
            if answer["choice"] not in criteria or not 0 <= confidence <= 1:
                raise ValueError("Invalid decision")
            return {"label": answer["choice"], "confidence": confidence,
                    "probabilities": answer.get("probabilities"),
                    "input_tokens": result.get("usage", {}).get("input_tokens"),
                    "model": self.judge}
        except (KeyError, TypeError, ValueError) as error:
            raise ModelError("Laya did not return a valid typed decision.") from error
