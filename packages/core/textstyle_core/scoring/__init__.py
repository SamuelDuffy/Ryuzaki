"""Scorers (Scorer protocol): char n-gram TF-IDF and pooled embedding cosine."""

from .char_ngram import CharNgramTfidf, NotFittedError
from .embedding import EmbeddingCosineScorer

__all__ = ["CharNgramTfidf", "EmbeddingCosineScorer", "NotFittedError"]
