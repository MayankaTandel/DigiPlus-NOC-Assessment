
import time
import multiprocessing
import pipeline


def main():
    for workers in [1, 4]:
        print("\n==============================")
        print(f"BENCHMARK: {workers} WORKER(S)")
        print("==============================")

        start = time.perf_counter()

        result = pipeline.run_pipeline(workers=workers)

        elapsed = time.perf_counter() - start
        rows = result["clean_readings"]
        speed = rows / elapsed

        print(f"Workers: {workers}")
        print(f"Clean readings: {rows}")
        print(f"Execution time: {elapsed:.2f} seconds")
        print(f"Rows per second: {speed:.2f}")


if __name__ == "__main__":
    multiprocessing.freeze_support()
    main()
