/**
 * 默认产品标识图片：frontend/public/portal-logo.svg（Next 以 /portal-logo.svg 提供）。
 *
 * 页面上所有默认 logo 位置、以及浏览器标签的图标，都只引用这一个常量；后台配置了自定义
 * logo 时改用 branding.product_logo_url。后续接入数据库时，只需要在这里换成后台下发的
 * 默认地址（或统一改走 branding 字段），页面无需再改。
 */
export const DEFAULT_PRODUCT_LOGO_SRC = "/portal-logo.svg";
