import logoSvg from "../svg/logo.svg";

export const logoUrl = URL.createObjectURL(
  new Blob([logoSvg], { type: "image/svg+xml" }),
);
