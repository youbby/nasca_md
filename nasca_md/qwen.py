"""CPU-only Qwen inference. Imported only in the local model worker."""

from __future__ import annotations

import json
import os
from contextlib import closing
from pathlib import Path

from cyllama.llama import llama_cpp as llama

from .organize import ROLES

_MAX_TOKENS = 512
_Q8_0 = 8  # ggml_type for the 8-bit key and value caches


def _grammar(keys: list[str]) -> str:
    """Constrain generation to the input keys in order, with one role per key."""
    def literal(value: str) -> str:
        # A JSON string inside a quoted GBNF literal. Keep Korean labels as UTF-8.
        return json.dumps(json.dumps(value, ensure_ascii=False), ensure_ascii=False)

    fields = ' ws "," ws '.join(f'{literal(key)} ws ":" ws role' for key in keys)
    roles = " | ".join(map(literal, ROLES))
    return f'root ::= "{{" ws {fields} ws "}}"\nrole ::= {roles}\nws ::= [ \\t\\n]{{0,3}}\n'


class Qwen:
    def __init__(self, path: Path):
        llama.disable_logging()
        llama.ggml_backend_load_all()
        weights = llama.LlamaModelParams()
        weights.n_gpu_layers = 0
        # Avoid keeping both a mapping and a repacked copy resident on 8 GB PCs.
        if hasattr(weights, "load_mode"):
            weights.load_mode = llama.LLAMA_LOAD_MODE_NONE
        else:  # cyllama 0.2 on Python 3.11
            weights.use_mmap = False
        self.model = llama.LlamaModel(str(path), weights)
        try:
            if self.model.meta_val_str("general.architecture") != "qwen3":
                raise ValueError("Expected a Qwen3 text model")
            self.vocab = self.model.get_vocab()
            params = llama.LlamaContextParams()
            params.n_ctx = 4096
            params.n_batch = params.n_ubatch = 128
            params.n_threads = params.n_threads_batch = min(4, os.cpu_count() or 2)
            params.flash_attn_type = 1
            params.type_k = params.type_v = _Q8_0
            self.context = llama.LlamaContext(self.model, params)
        except Exception:
            self.model.close()
            raise

    def close(self):
        try:
            self.context.close()
        finally:
            self.model.close()

    def complete(self, prompt: str, keys: list[str]) -> str:
        ctx = self.context
        tokens = self.vocab.tokenize(prompt, add_special=True, parse_special=True)
        if not tokens or len(tokens) + _MAX_TOKENS > ctx.n_ctx:
            raise ValueError("Context limit exceeded")
        ctx.kv_cache_clear()
        with closing(llama.LlamaSampler(llama.LlamaSamplerChainParams())) as sampler:
            sampler.add_grammar(self.vocab, _grammar(keys), "root")
            sampler.add_greedy()
            for start in range(0, len(tokens), ctx.n_batch):
                ctx.decode(llama.llama_batch_get_one(tokens[start:start + ctx.n_batch], start))
            response = []
            for index in range(_MAX_TOKENS):
                token = sampler.sample(ctx, -1)
                if self.vocab.is_eog(token):
                    return self.vocab.detokenize(response, text_len_max=8192)
                response.append(token)
                ctx.decode(llama.llama_batch_get_one([token], len(tokens) + index))
        raise ValueError("Incomplete Qwen response")
