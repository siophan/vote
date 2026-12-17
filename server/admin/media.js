function adminImageUrl(value) {
  if (/^https?:\/\//i.test(value)) return value;
  if (/^upload:[a-z]+\/[0-9a-f]{64}\.webp$/.test(value)) return "/static/uploads/" + value.slice(7);
  return /^[\w.-]+$/.test(value || "") ? "/static/assets/" + encodeURIComponent(value) : "";
}

/* Keep the stored reference in the original control so every form saves it normally. */
function imagePicker(input, scope, api, imageUrl = adminImageUrl) {
  const label = input.parentElement;
  const title = label.firstChild.textContent.trim();
  const field = document.createElement("fieldset");
  field.className = "media-field";
  field.innerHTML = '<legend></legend><div class="media-body"><div class="media-preview"><img alt="" hidden><span>暂无图片</span></div><div><label class="btn small file-button"><span>选择图片</span><input type="file" accept="image/jpeg,image/png,image/webp"></label> <button type="button" class="btn small clear-media">清除</button><p class="hint" role="status"></p></div></div><details><summary>使用图片地址</summary></details>';
  label.replaceWith(field);
  field.querySelector("legend").textContent = title;
  field.querySelector("details").append(input);
  input.setAttribute("aria-label", title + "地址");
  const img = field.querySelector("img"), empty = img.nextElementSibling;
  const file = field.querySelector('[type="file"]'), status = field.querySelector('[role="status"]');
  file.setAttribute("aria-label", "上传" + title);
  function preview() {
    const value = input.value.trim();
    const src = imageUrl(value);
    img.hidden = !src; empty.hidden = !!src;
    empty.textContent = "暂无图片";
    if (src) img.src = src; else img.removeAttribute("src");
    field.querySelector(".file-button span").textContent = value ? "替换图片" : "选择图片";
  }
  img.onerror = () => { img.hidden = true; empty.hidden = false; empty.textContent = "无法预览"; };
  const guide = "JPG、PNG 或 WebP，最大 8 MB";
  status.textContent = guide;
  preview();
  let version = 0;
  input.addEventListener("input", () => {
    version++; file.value = ""; file.setCustomValidity(""); status.textContent = guide; preview();
  });
  field.querySelector(".clear-media").onclick = () => {
    input.value = ""; input.dispatchEvent(new Event("input", {bubbles:true}));
  };
  file.onchange = async () => {
    const selected = file.files[0];
    if (!selected) return;
    const ticket = ++version;
    try {
      if (selected.size > 8 * 1024 * 1024) throw Error("图片超过 8 MB，请重新选择");
      file.setCustomValidity("请等待图片上传完成");
      status.textContent = "正在上传…";
      const payload = new FormData();
      payload.append("file", selected);
      const path = scope === "products" ? "/admin/products/image" : "/admin/media/" + scope;
      const saved = await api(path, {method:"POST", body:payload});
      if (ticket !== version || !field.isConnected) return;
      input.value = saved.image;
      input.dispatchEvent(new Event("input", {bubbles:true}));
      status.textContent = "图片已上传，保存配置后生效";
    } catch (err) {
      if (ticket !== version) return;
      status.textContent = err.message;
      file.setCustomValidity(err.message);
    }
  };
}
