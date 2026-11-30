"use client";

import { forwardRef, type ComponentProps } from "react";
import Link from "next/link";
import { useClinicalNavigation } from "./navigation-context";

type Props = Omit<ComponentProps<typeof Link>, "href"> & { href: string };
/** Native link semantics are retained for modified clicks, downloads and new tabs. */
const NavigationLink = forwardRef<HTMLAnchorElement, Props>(function NavigationLink({ href, onClick, onMouseEnter, onFocus, replace, scroll, prefetch, ...props }, ref) {
  const navigation = useClinicalNavigation();
  const internal = href.startsWith("/") && !href.startsWith("//");
  const intent = () => { if (internal && prefetch !== false) navigation?.prefetch(href); };
  return <Link {...props} ref={ref} href={href} replace={replace} scroll={scroll} prefetch={prefetch ?? true}
    data-navigation-pending={navigation?.pending && navigation.destination === href ? "true" : undefined}
    onMouseEnter={event => { onMouseEnter?.(event); intent(); }}
    onFocus={event => { onFocus?.(event); intent(); }}
    onClick={event => {
      onClick?.(event);
      if (!navigation || !internal || event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey || (event.currentTarget.target && event.currentTarget.target !== "_self") || event.currentTarget.hasAttribute("download")) return;
      if (href === `${window.location.pathname}${window.location.search}${window.location.hash}`) return;
      event.preventDefault();
      navigation.navigate(href, { replace, scroll });
    }} />;
});
export default NavigationLink;
