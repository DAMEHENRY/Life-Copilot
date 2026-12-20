"""Read-only Kai adapter. Use the original weights, released vectors and source IDs."""

import functools
import os
from pathlib import Path

os.environ.update(
    HF_HUB_OFFLINE="1",
    TRANSFORMERS_OFFLINE="1",
    TOKENIZERS_PARALLELISM="false",
    OPENBLAS_NUM_THREADS="1",
)

import numpy as np
import qwen_recall as q
import torch
from transformers import AutoModel, AutoTokenizer

B = Path(__file__).resolve().parent
q.MODELS = B / "models"
q.INDEX = B / "payload/index.sqlite"
torch.set_num_threads(6)
torch.set_num_interop_threads(1)
layout = {}


def move(t):
    if torch.is_tensor(t):
        return t.to("cuda")
    if isinstance(t, tuple):
        return tuple(map(move, t))
    if isinstance(t, dict):
        return {k: move(v) for k, v in t.items()}
    return t


def bridge(module, args, kwargs):
    return move(args), move(kwargs)


@functools.lru_cache(maxsize=2)
def component(name):
    path = q.MODELS / name
    tok = AutoTokenizer.from_pretrained(
        str(path), padding_side="left", local_files_only=True
    )
    model = AutoModel.from_pretrained(
        str(path),
        torch_dtype=torch.bfloat16,
        attn_implementation="sdpa",
        local_files_only=True,
    ).eval()
    free = torch.cuda.mem_get_info()[0] // 2**20 if torch.cuda.is_available() else 0
    if name == q.RANK:
        if free >= 2000:
            model.to("cuda")
    else:
        # Reserve the ranker, activations and desktop headroom, also when ranker isn't hot yet.
        reserve = 1450 + (0 if q.RANK in layout else 1230)
        count = max(
            0,
            min(
                int(os.getenv("KAI_MAX_GPU_LAYERS", "36")),
                len(model.layers),
                int((free - reserve) // 198),
            ),
        )
        if count:
            for layer in model.layers[-count:]:
                layer.to("cuda")
            model.norm.to("cuda")
            for layer in model.layers[-count:]:
                layer.register_forward_pre_hook(bridge, with_kwargs=True)
    layout[name] = {
        "cuda_layers": sum(next(layer.parameters()).is_cuda for layer in model.layers),
        "layers": len(model.layers),
        "dtype": str(model.dtype),
        "vram_allocated_MiB": round(torch.cuda.memory_allocated() / 2**20),
    }
    return tok, model


def encode(texts):
    tok, model = component(q.EMBED)
    with torch.inference_mode():
        inputs = tok(
            texts, padding=True, truncation=True, max_length=512, return_tensors="pt"
        )
        z = model(**inputs, use_cache=False).last_hidden_state[:, -1, :].float()
        out = torch.nn.functional.normalize(z).cpu().numpy()
    if (
        out.shape != (len(texts), 2560)
        or not np.isfinite(out).all()
        or not np.allclose(np.linalg.norm(out, axis=1), 1, atol=0.002)
    ):
        raise ValueError("invalid vectors")
    return out


def rerank(query, texts):
    import torch

    tok, model = component(q.RANK)
    prompt = (
        "<|im_start|>system\nJudge whether the Document meets the requirements based on the Query "
        'and the Instruct provided. Note that the answer can only be "yes" or "no".<|im_end|>\n<|im_start|>user\n'
    )
    prefix = tok.encode(
        prompt + f"<Instruct>: {q.TASK}\n<Query>: {query}\n<Document>: ",
        add_special_tokens=False,
    )
    suffix = tok.encode(
        "<|im_end|>\n<|im_start|>assistant\n<think>\n\n</think>\n\n",
        add_special_tokens=False,
    )
    seq = [
        prefix + tok.encode(t, add_special_tokens=False)[:384] + suffix for t in texts
    ]
    if max(map(len, seq)) >= 2048:
        raise ValueError("query too long for local reranking")
    out = []
    with torch.inference_mode():
        weight = (
            model.get_input_embeddings()
            .weight[tok.convert_tokens_to_ids(["no", "yes"])]
            .float()
        )
        for i in range(0, len(seq), 6):
            batch = tok.pad(
                {"input_ids": seq[i : i + 6]}, padding=True, return_tensors="pt"
            ).to(model.device)
            z = model(**batch, use_cache=False).last_hidden_state[:, -1, :].float()
            out.extend(torch.softmax(z @ weight.T, dim=1)[:, 1].cpu().tolist())
    if not np.isfinite(out).all():
        raise ValueError("invalid reranker scores")
    return out


q.encode = encode
q.component = component
q.rerank = rerank
