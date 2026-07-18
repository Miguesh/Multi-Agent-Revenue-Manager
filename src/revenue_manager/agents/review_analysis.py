"""Deterministic review sentiment and theme agent."""

from __future__ import annotations

import re
from collections import Counter

from revenue_manager.agents.base import BaseAgent
from revenue_manager.application.agent_catalog import declaration_for
from revenue_manager.application.models import (
    AgentExecutionContext,
    AgentName,
    AgentStatus,
    OptimizationRequest,
    ReviewAnalysisOutput,
)
from revenue_manager.application.tool_models import ReviewSignalInput, ReviewSignalOutput
from revenue_manager.application.tooling import ToolInvocationError

_POSITIVE_WORDS = frozenset(
    {"excellent", "great", "love", "fast", "reliable", "easy", "quality", "value"}
)
_NEGATIVE_WORDS = frozenset(
    {"bad", "poor", "slow", "broken", "difficult", "expensive", "late", "refund"}
)
_THEMES: dict[str, frozenset[str]] = {
    "price": frozenset({"price", "cost", "cheap", "expensive", "value"}),
    "quality": frozenset({"quality", "durable", "broken", "reliable"}),
    "delivery": frozenset({"delivery", "shipping", "late", "fast"}),
    "service": frozenset({"service", "support", "refund", "help"}),
    "usability": frozenset({"easy", "difficult", "simple", "use"}),
}


class ReviewAnalysisAgent(BaseAgent[OptimizationRequest, ReviewAnalysisOutput]):
    """Extract explainable sentiment and themes without an LLM dependency."""

    declaration = declaration_for(AgentName.REVIEW_ANALYSIS)
    name = declaration.name.value
    supported_tools = declaration.supported_tools

    async def run(
        self, request: OptimizationRequest, context: AgentExecutionContext
    ) -> ReviewAnalysisOutput:
        reviews = request.reviews
        if not reviews:
            output = ReviewAnalysisOutput(
                status=AgentStatus.PARTIAL,
                confidence=0.0,
                summary="No reviews were supplied; sentiment was treated as neutral.",
                warnings=["Customer perception is not represented in this run."],
            )
            return await self._finalize(output, request, context)

        if self.tool_executor is not None:
            try:
                analysis = await self._invoke_tool(
                    name="review_signal_analyzer",
                    payload=ReviewSignalInput(reviews=reviews),
                    output_model=ReviewSignalOutput,
                    context=context,
                )
            except ToolInvocationError:
                output = ReviewAnalysisOutput(
                    status=AgentStatus.PARTIAL,
                    confidence=0,
                    summary="Customer reviews could not be analyzed safely.",
                    warnings=["The review analysis tool failed or exceeded its budget."],
                )
                return await self._finalize(output, request, context)
            sentiment = analysis.sentiment_score
            average_rating = analysis.average_rating
            positive_theme_names = analysis.positive_themes
            negative_theme_names = analysis.negative_themes
            confidence = analysis.confidence
        else:
            rating_sentiment = sum((review.rating - 3) / 2 for review in reviews) / len(reviews)
            positive_count = 0
            negative_count = 0
            positive_themes: Counter[str] = Counter()
            negative_themes: Counter[str] = Counter()
            for review in reviews:
                tokens = set(re.findall(r"[a-z]+", review.text.lower()))
                positive_count += len(tokens & _POSITIVE_WORDS)
                negative_count += len(tokens & _NEGATIVE_WORDS)
                target = (
                    positive_themes
                    if review.rating >= 4
                    else negative_themes
                    if review.rating <= 2
                    else None
                )
                if target is not None:
                    for theme, keywords in _THEMES.items():
                        if tokens & keywords:
                            target[theme] += 1

            keyword_total = positive_count + negative_count
            text_sentiment = (
                (positive_count - negative_count) / keyword_total if keyword_total else 0.0
            )
            sentiment = max(-1.0, min(1.0, 0.7 * rating_sentiment + 0.3 * text_sentiment))
            average_rating = sum(review.rating for review in reviews) / len(reviews)
            positive_theme_names = [theme for theme, _ in positive_themes.most_common(3)]
            negative_theme_names = [theme for theme, _ in negative_themes.most_common(3)]
            confidence = min(1.0, len(reviews) / 20)
        evidence = [
            self._evidence(
                index=index,
                claim="Customer review rating",
                value={"rating": review.rating},
                provenance=review.provenance,
            )
            for index, review in enumerate(reviews, start=1)
        ]
        output = ReviewAnalysisOutput(
            status=AgentStatus.SUCCESS,
            confidence=confidence,
            summary=f"Customer sentiment is {sentiment:+.2f} across {len(reviews)} reviews.",
            evidence=evidence,
            average_rating=average_rating,
            sentiment_score=sentiment,
            review_count=len(reviews),
            positive_themes=positive_theme_names,
            negative_themes=negative_theme_names,
        )
        return await self._finalize(output, request, context)
