"use client";

import { useMemo } from "react";
import { NextIntlClientProvider, useMessages, type AbstractIntlMessages } from "next-intl";

/** Merges route-scoped translation namespaces onto RootLayout's client messages without re-sending core namespaces. */
export function MergeIntlMessages({
  locale,
  messages,
  children,
}: {
  locale: string;
  messages: AbstractIntlMessages;
  children: React.ReactNode;
}) {
  const parentMessages = useMessages();
  const merged = useMemo(() => ({ ...parentMessages, ...messages }), [parentMessages, messages]);
  return (
    <NextIntlClientProvider locale={locale} messages={merged}>
      {children}
    </NextIntlClientProvider>
  );
}
