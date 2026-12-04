"""Tests der Bausteine, die ohne Modell und ohne Netz laufen: Dequantisierung, SVD-Eingriffe, Fake-Quantisierung,
Kennzahlen und Prompt-Material."""
import math
import random
import unicodedata

import pytest
import torch

import common as C
import prompts as P


@pytest.fixture
def weight():
    return torch.randn(256, 512, generator=torch.Generator().manual_seed(0), dtype=torch.float64) * 0.02


def test_config_names_the_five_targets_recoding_first():
    cfg, digest = C.load_config()
    assert len(digest) == 64
    names = [t["name"] for t in C.targets(cfg)]
    assert names == ["L33_E228", "L21_E166", "L30_E142", "L30_E81", "L24_E124"]
    assert all(layer % 4 != 3 for layer in C.target_layers(cfg))


def test_dequant_multiplies_each_block_by_its_scale():
    w = torch.arange(16, dtype=torch.float32).reshape(4, 4).to(torch.float8_e4m3fn)
    scale = torch.tensor([[1.0, 2.0], [3.0, 4.0]], dtype=torch.bfloat16)
    out = C.dequant(w, scale)
    assert out.dtype == torch.float64
    assert out[0, 0] == 0 and out[0, 3] == 3 * 2 and out[3, 0] == 12 * 3 and out[3, 3] == 15 * 4


def test_dequant_rejects_a_scale_that_does_not_tile_the_matrix():
    with pytest.raises(ValueError):
        C.dequant(torch.zeros(4, 6), torch.ones(3, 2))


def test_truncate_keeps_exactly_the_requested_rank(weight):
    parts = C.svd_parts(weight)
    assert torch.allclose(C.truncate(parts, 256), weight, atol=1e-12)
    cut = C.truncate(parts, 64)
    assert torch.linalg.matrix_rank(cut) == 64
    assert math.isclose(float(cut.norm() ** 2), float((parts[1][:64] ** 2).sum()), rel_tol=1e-9)


def test_damp_top_removes_the_requested_energy_and_leaves_the_tail(weight):
    parts = C.svd_parts(weight)
    energy = float((parts[1][128:] ** 2).sum())
    damped, m, factor = C.damp_top(parts, energy)
    assert math.isclose(float(weight.norm() ** 2 - damped.norm() ** 2), energy, rel_tol=1e-9)
    s = torch.linalg.svdvals(damped)
    assert 0 < factor < 1 and m >= 16
    assert torch.allclose(torch.sort(s).values, torch.sort(torch.cat([parts[1][:m] * factor, parts[1][m:]])).values, atol=1e-12)


def test_damp_top_refuses_more_energy_than_the_matrix_has(weight):
    parts = C.svd_parts(weight)
    with pytest.raises(ValueError):
        C.damp_top(parts, 2 * float((parts[1] ** 2).sum()))


@pytest.mark.parametrize("fmt,bound", [("e4m3", 0.04), ("e5m2", 0.08)])
def test_fake_fp8_is_idempotent_and_close(weight, fmt, bound):
    w = weight.float()
    q = C.fq_fp8(w, fmt)
    assert torch.equal(C.fq_fp8(q, fmt), q)
    assert 0 < float((q - w).norm() / w.norm()) < bound


def test_fake_fp8_per_block_reproduces_the_checkpoint_scheme(weight):
    w = weight.float()
    q = C.fq_fp8(w, "e4m3", block=128)
    scale = w.abs().reshape(2, 128, 4, 128).amax(dim=(1, 3)) / 448.0
    stored = (w / scale.repeat_interleave(128, 0).repeat_interleave(128, 1)).to(torch.float8_e4m3fn)
    assert torch.allclose(C.dequant(stored, scale, torch.float32), q)


@pytest.mark.parametrize("bits", [8, 4])
def test_fake_int_lies_on_the_grid_of_each_row(weight, bits):
    w = weight.float()
    q = C.fq_int(w, bits, dim=1)
    scale = w.abs().amax(dim=1, keepdim=True) / (2 ** (bits - 1) - 1)
    steps = q / scale
    assert torch.allclose(steps, steps.round(), atol=1e-4)
    assert float((q - w).abs().max()) <= float(scale.max()) / 2 + 1e-7
    assert float(steps.abs().max()) <= 2 ** (bits - 1) - 1 + 1e-3


def test_expert_out_is_swiglu():
    g = torch.Generator().manual_seed(1)
    gate, up, down, x = torch.randn(8, 4, generator=g), torch.randn(8, 4, generator=g), torch.randn(4, 8, generator=g), torch.randn(3, 4, generator=g)
    want = torch.stack([down @ (torch.nn.functional.silu(gate @ v) * (up @ v)) for v in x])
    assert torch.allclose(C.expert_out((gate, up, down), x), want, atol=1e-6)


def test_levenshtein():
    assert C.levenshtein("kitten", "sitting") == 3
    assert C.levenshtein("", "abc") == 3
    assert C.levenshtein("gbɛtɔ", "gbeto") == 2


class Tok:
    def decode(self, ids):
        return "".join("abcdefghij"[i] for i in ids)


def logits_for(pred, sharp=20.0):
    out = torch.zeros(len(pred), 10)
    out[torch.arange(len(pred)), torch.tensor(pred)] = sharp
    return out


def test_score_exact_only_if_every_argmax_is_gold():
    gold = [1, 2, 3, 9]                                # 9 steht für die Endmarke
    hit = C.score(Tok(), logits_for(gold), gold, "bcd")
    assert hit["exact"] and hit["cer"] == 0 and hit["first_error"] is None and hit["entropy"] < 1e-6
    miss = C.score(Tok(), logits_for([1, 5, 3, 9]), gold, "bcd")
    assert not miss["exact"] and miss["first_error"] == 1 and miss["token_accuracy"] == 0.75
    assert math.isclose(miss["cer"], 1 / 3)
    flat = C.score(Tok(), torch.zeros(4, 10), gold, "bcd")
    assert math.isclose(flat["entropy"], math.log(10), rel_tol=1e-5)
    both = C.summarize([hit, miss])
    assert both["n"] == 2 and both["exact_match"] == 0.5 and math.isclose(both["cer"], 1 / 6)


def test_silhouette_separates_clusters_from_noise():
    g = torch.Generator().manual_seed(2)
    centers = torch.eye(4)[:3] * 5
    labels = [c for c in "abc" for _ in range(6)]
    tight = torch.cat([centers[i] + 0.05 * torch.randn(6, 4, generator=g) for i in range(3)])
    assert C.silhouette(tight, labels) > 0.95
    assert abs(C.silhouette(torch.randn(18, 4, generator=g), labels)) < 0.3


def test_lookup_scores_tell_additive_from_lookup_codes():
    g = torch.Generator().manual_seed(3)
    letters = sorted(P.DOTS)
    feats = torch.tensor([[float(str(d) in P.DOTS[c]) for d in range(1, 7)] for c in letters], dtype=torch.float64)
    additive = feats @ torch.randn(6, 32, generator=g, dtype=torch.float64) + 3.0
    lookup = torch.randn(len(letters), 32, generator=g, dtype=torch.float64)
    labels = [c for c in letters for _ in range(2)]
    add = C.lookup_scores(additive.repeat_interleave(2, 0), labels, P.DOTS)
    look = C.lookup_scores(lookup.repeat_interleave(2, 0), labels, P.DOTS)
    assert add["S_add"] > 0.99 and look["S_add"] < 0.2
    assert look["S_lookup"] > 0.9 and look["loo_centroid_accuracy"] == 1.0 and math.isclose(look["chance"], 1 / 26)


def test_loo_centroid_accuracy_is_at_chance_without_structure():
    g = torch.Generator().manual_seed(4)
    labels = [c for c in "abcdefghij" for _ in range(8)]
    assert C.loo_centroid_accuracy(torch.randn(80, 64, generator=g), labels) < 0.3
    cent = torch.randn(10, 64, generator=g)
    assert C.loo_centroid_accuracy(cent.repeat_interleave(8, 0) + 0.1 * torch.randn(80, 64, generator=g), labels) == 1.0


def test_sign_test():
    assert C.sign_test(0, 0) == 1.0 and C.sign_test(3, 3) == 1.0
    assert math.isclose(C.sign_test(5, 0), 2 / 32) and math.isclose(C.sign_test(0, 10), 2 / 1024)


def test_length_batches_never_mix_lengths():
    seqs = [[1] * n for n in (3, 5, 3, 5, 5, 2)]
    groups, tensors = C.length_batches(seqs, max_tokens=10)
    assert sorted(k for g in groups for k in g) == list(range(6))
    for g, t in zip(groups, tensors):
        assert {len(seqs[k]) for k in g} == {t.shape[1]} and t.numel() <= 10


def test_braille_cells_follow_the_dot_numbers():
    assert P.BRAILLE["a"] == "⠁" and P.BRAILLE["c"] == "⠉" and P.BRAILLE["z"] == "⠵"
    assert len(set(P.BRAILLE.values())) == 26


def test_antipalindromes_differ_only_in_the_middle():
    pairs = P._antipalindromes(random.Random(263310))
    assert len(pairs) == 30 and len({p[0] for p in pairs}) == 30
    for _, left, a, b, right in pairs:
        assert a != b and len(left) == len(right)
    hexd = "0123456789abcdef"
    _, left, _, _, right = pairs[0]
    assert right == "".join(hexd[15 - hexd.index(c)] for c in reversed(left))


def test_fongbe_material_is_complete_and_uses_fon_letters():
    fon = P.fongbe_material()
    assert len(fon["prose_fon"]) == len(fon["prose_eng"]) == 30
    assert len(set(fon["words_special"])) == 30 and all(any(c in w for c in "ɛɔɖ") for w in fon["words_special"])
    assert len(set(fon["words_ascii"])) == 30 and all(set(w) <= set(P.DOTS) for w in fon["words_ascii"])
    assert len(set(fon["phrases"])) == 30
    for text in fon["prose_fon"] + fon["phrases"]:
        assert unicodedata.normalize("NFC", text) == text
    for pre, a, b, post, _ in fon["pairs"]["d_tail"]:
        assert "ɖ" in a and b == a.replace("ɖ", "d", 1)
    for pre, a, b, post, _ in fon["pairs"]["acute_combining"]:
        assert "́" in b and unicodedata.normalize("NFC", b) != a


def test_fill_encodes_the_inserted_value():
    assert P._fill("x {b64:kl = {v}} y", "-0.15") == "x " + P.b64("kl = -0.15") + " y"
