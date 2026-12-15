// Offers text as a file download through a short-lived Blob URL.
export function downloadTextFile(filename: string, text: string): void {
    const url = URL.createObjectURL(new Blob([text], { type: "text/plain;charset=utf-8" }));
    const link = document.createElement("a");
    link.href = url;
    link.download = filename;
    document.body.append(link);
    link.click();
    link.remove();
    // Revoked on the next tick so the browser has started reading the Blob.
    setTimeout(() => URL.revokeObjectURL(url), 0);
}
