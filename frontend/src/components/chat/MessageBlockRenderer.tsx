"use client";

import React from "react";
import ArtifactCard from "@/components/chat/ArtifactCard";
import { MarkdownRenderer } from "@/components/chat/MarkdownRenderer";
import type { ArtifactPanelData } from "@/components/chat/ArtifactPanel";
import type { ChatMessageBlock, ChatToolBlock } from "@/lib/messageBlocks";

type MessageBlockRendererProps = {
  block: ChatMessageBlock;
  chatArtifactsEnabled: boolean;
  onOpenArtifact?: (data: ArtifactPanelData) => void;
  showStreamingCursor?: boolean;
  renderToolBlock?: (block: ChatToolBlock) => React.ReactNode;
};

function StreamingCursor() {
  return <span className="inline-block h-[1em] w-[2px] animate-blink bg-foreground/70 ml-0.5 align-middle" />;
}

export function MessageBlockRenderer({
  block,
  chatArtifactsEnabled,
  onOpenArtifact,
  showStreamingCursor = false,
  renderToolBlock,
}: MessageBlockRendererProps) {
  if (block.type === "text") {
    if (!block.markdown) {
      return <span>{block.text}</span>;
    }

    if (block.renderAsPre) {
      return (
        <React.Fragment>
          <pre className="text-xs whitespace-pre-wrap font-mono opacity-60 max-h-[400px] overflow-auto">
            {block.text}
          </pre>
          {showStreamingCursor ? <StreamingCursor /> : null}
        </React.Fragment>
      );
    }

    return (
      <React.Fragment>
        <MarkdownRenderer
          content={block.text}
          enableArtifactPanel={!!onOpenArtifact}
          onOpenArtifact={onOpenArtifact}
        />
        {showStreamingCursor ? <StreamingCursor /> : null}
      </React.Fragment>
    );
  }

  if (block.type === "artifact") {
    return (
      <ArtifactCard
        segment={block.segment}
        artifactId={block.artifactId}
        isLatestAssistantMessage={block.isLatestAssistantMessage}
        onOpenPanel={onOpenArtifact}
        interactiveEnabled={chatArtifactsEnabled}
        meta={block.meta}
      />
    );
  }

  if (block.type === "tool") {
    return <React.Fragment>{renderToolBlock?.(block) ?? null}</React.Fragment>;
  }

  return null;
}
