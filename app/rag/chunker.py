class TextChunker:

    def __init__(self, chunk_size=500, overlap=100):
        if not 0 <= overlap < chunk_size:  # split() would never finish
            raise ValueError("overlap must be smaller than chunk_size")
        self.chunk_size = chunk_size
        self.overlap = overlap

    def split(self, text):

        chunks = []

        start = 0

        while start < len(text):

            end = start + self.chunk_size

            chunks.append(text[start:end])

            start += self.chunk_size - self.overlap

        return chunks


text_chunker = TextChunker()